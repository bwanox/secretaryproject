from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from .analysis import PromptAnalysis
from .context_builder import AssistantRequestContext


@dataclass
class PromptComposerResult:
    system_context: Optional[str]
    profile: str
    section_tokens: Dict[str, int] = field(default_factory=dict)
    dropped_sections: List[str] = field(default_factory=list)
    attachment_utility: float = 0.0
    memory_utility: float = 0.0
    attachment_blocks_used: int = 0
    memory_lines_used: int = 0


class AssistantPromptComposer:
    """Builds final system context with precedence, dedupe, and token budgets."""

    SECTION_ORDER: Tuple[str, ...] = (
        "safety",
        "task",
        "attachment_rag",
        "memory",
        "persona",
        "style",
    )

    # safety 10%, task 25%, attachment/rag 30%, memory 20%, persona/style 15%
    SECTION_BUDGET_RATIOS: Dict[str, float] = {
        "safety": 0.10,
        "task": 0.25,
        "attachment_rag": 0.30,
        "memory": 0.20,
        "persona": 0.08,
        "style": 0.07,
    }

    _STOP_WORDS: Set[str] = {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "your",
        "you",
        "about",
        "what",
        "when",
        "where",
        "which",
        "would",
        "could",
        "should",
        "have",
        "has",
        "had",
        "please",
    }

    def __init__(self, host: Any) -> None:
        self._host = host

    def select_profile(
        self,
        *,
        prompt_for_llm: str,
        analysis: PromptAnalysis,
        has_attachment_context: bool,
    ) -> str:
        text = (prompt_for_llm or "").lower()
        if analysis.high_risk_mental or analysis.mental_support_request or analysis.emotion in ("distress", "overwhelmed"):
            return "support"
        if self._host._is_complex_task(prompt_for_llm):
            return "complex"
        if analysis.intent == "task":
            return "complex"
        if has_attachment_context and any(k in text for k in ("analyze", "summarize", "extract", "review", "explain")):
            return "complex"
        if analysis.is_short:
            return "casual"
        return "general"

    def should_build_memory_context(
        self,
        *,
        profile: str,
        prompt_for_llm: str,
        analysis: PromptAnalysis,
        has_attachment_context: bool,
        memory_blend_requested: bool,
    ) -> bool:
        if memory_blend_requested:
            return True
        if self._host._is_identity_memory_query(prompt_for_llm):
            return True
        if has_attachment_context and profile in ("casual", "support"):
            return False
        if profile in ("casual", "support"):
            return False
        if analysis.is_short and profile != "complex":
            return False
        return True

    def should_build_decision_frame(
        self,
        *,
        profile: str,
        analysis: PromptAnalysis,
        memory_context: Optional[str],
    ) -> bool:
        if not memory_context:
            return False
        if profile != "complex":
            return False
        if analysis.is_short:
            return False
        if analysis.mental_support_request:
            return False
        return True

    def compose(
        self,
        *,
        prompt_for_llm: str,
        request_context: AssistantRequestContext,
        analysis: PromptAnalysis,
        profile: str,
        safety_lines: Optional[List[str]] = None,
        task_lines: Optional[List[str]] = None,
        style_lines: Optional[List[str]] = None,
        memory_context: Optional[str] = None,
        decision_frame: Optional[str] = None,
        memory_blend_requested: bool = False,
        attachment_top_k_override: Optional[int] = None,
        memory_top_k_override: Optional[int] = None,
    ) -> PromptComposerResult:
        total_budget = self._env_int("ASSISTANT_SYSTEM_CONTEXT_TOKEN_BUDGET", 2200, 600, 12000)
        section_budgets: Dict[str, int] = {
            name: max(1, int(total_budget * self.SECTION_BUDGET_RATIOS.get(name, 0.0)))
            for name in self.SECTION_ORDER
        }

        concerns_seen: Set[str] = set()
        dedupe_seen: Set[str] = set()
        dropped_sections: List[str] = []
        section_tokens: Dict[str, int] = {}
        section_texts: Dict[str, str] = {name: "" for name in self.SECTION_ORDER}
        attachment_utility = 0.0
        memory_utility = 0.0
        attachment_blocks_used = 0
        memory_lines_used = 0

        safety_text = self._build_section_text(
            lines=safety_lines or [],
            concerns_seen=concerns_seen,
            dedupe_seen=dedupe_seen,
        )
        if safety_text:
            section_texts["safety"] = safety_text

        task_base_lines: List[str] = []
        if request_context.time_context:
            task_base_lines.append(request_context.time_context)
        task_base_lines.extend(task_lines or [])
        task_text = self._build_section_text(
            lines=task_base_lines,
            concerns_seen=concerns_seen,
            dedupe_seen=dedupe_seen,
        )
        if task_text:
            section_texts["task"] = task_text

        attachment_text, attachment_utility, attachment_blocks_used = self._build_attachment_rag_text(
            prompt_for_llm=prompt_for_llm,
            request_context=request_context,
            profile=profile,
            token_budget=section_budgets["attachment_rag"],
            top_k_override=attachment_top_k_override,
        )
        if attachment_text:
            attachment_text = self._build_section_text(
                lines=attachment_text.splitlines(),
                concerns_seen=concerns_seen,
                dedupe_seen=dedupe_seen,
            )
            section_texts["attachment_rag"] = attachment_text

        memory_text, memory_utility, memory_lines_used = self._build_memory_text(
            prompt_for_llm=prompt_for_llm,
            memory_context=memory_context or "",
            profile=profile,
            token_budget=section_budgets["memory"],
            memory_blend_requested=memory_blend_requested,
            top_k_override=memory_top_k_override,
        )
        if memory_text:
            memory_text = self._build_section_text(
                lines=memory_text.splitlines(),
                concerns_seen=concerns_seen,
                dedupe_seen=dedupe_seen,
            )
            section_texts["memory"] = memory_text

        persona_lines: List[str] = []
        if request_context.base_system_context:
            persona_lines.append(request_context.base_system_context)
        if request_context.mode_overlay:
            persona_lines.append(request_context.mode_overlay)
        if request_context.onboarding_context and profile in ("complex", "general"):
            persona_lines.append(request_context.onboarding_context)
        persona_text = self._build_section_text(
            lines=persona_lines,
            concerns_seen=concerns_seen,
            dedupe_seen=dedupe_seen,
        )
        if persona_text:
            section_texts["persona"] = persona_text

        style_merged: List[str] = list(style_lines or [])
        if decision_frame:
            style_merged.append(decision_frame)
        style_text = self._build_section_text(
            lines=style_merged,
            concerns_seen=concerns_seen,
            dedupe_seen=dedupe_seen,
        )
        if style_text:
            section_texts["style"] = style_text

        # Enforce section budgets. Safety/task are never truncated by policy.
        for section in self.SECTION_ORDER:
            text = section_texts.get(section, "")
            if not text:
                continue
            if section in ("safety", "task"):
                section_tokens[section] = self._estimate_tokens(text)
                continue
            budget = section_budgets.get(section, 1)
            clipped = self._summarize_to_token_budget(
                prompt_for_llm=prompt_for_llm,
                text=text,
                token_budget=budget,
                section=section,
            )
            if not clipped:
                dropped_sections.append(section)
                section_texts[section] = ""
                section_tokens[section] = 0
                continue
            section_texts[section] = clipped
            section_tokens[section] = self._estimate_tokens(clipped)

        ordered_texts: List[str] = []
        for section in self.SECTION_ORDER:
            text = section_texts.get(section, "").strip()
            if not text:
                continue
            header = section.upper().replace("_", "/")
            ordered_texts.append(f"[{header}]\n{text}")

        final_context = "\n\n".join(ordered_texts).strip() or None
        return PromptComposerResult(
            system_context=final_context,
            profile=profile,
            section_tokens=section_tokens,
            dropped_sections=dropped_sections,
            attachment_utility=attachment_utility,
            memory_utility=memory_utility,
            attachment_blocks_used=attachment_blocks_used,
            memory_lines_used=memory_lines_used,
        )

    def _build_attachment_rag_text(
        self,
        *,
        prompt_for_llm: str,
        request_context: AssistantRequestContext,
        profile: str,
        token_budget: int,
        top_k_override: Optional[int] = None,
    ) -> Tuple[str, float, int]:
        parts: List[str] = []
        guidance = request_context.attachment_instruction or request_context.attachment_followup_instruction
        if guidance:
            parts.append(guidance)

        file_context = request_context.file_context or ""
        if not file_context:
            return "\n\n".join(parts).strip(), 0.0, 0

        utility = self._utility_score(prompt_for_llm, file_context, "attachment")
        threshold = 0.12 if request_context.file_refs else 0.3
        if profile in ("casual", "support"):
            threshold += 0.15
        if utility < threshold:
            return "\n\n".join(parts).strip(), utility, 0

        top_k = int(top_k_override) if top_k_override is not None else self._env_int(
            "ASSISTANT_ATTACHMENT_TOP_K",
            3 if profile == "complex" else 2,
            1,
            8,
        )
        top_k = max(1, min(top_k, 8))
        blocks = self._split_file_blocks(file_context)
        ranked = sorted(
            blocks,
            key=lambda b: self._utility_score(prompt_for_llm, b, "attachment_block"),
            reverse=True,
        )[:top_k]
        selected = self._summarize_units_to_budget(
            prompt_for_llm=prompt_for_llm,
            units=ranked,
            token_budget=max(20, token_budget),
        )
        if selected:
            parts.append(selected)
        used = selected.count("File context:") if selected else 0
        return "\n\n".join(part for part in parts if part).strip(), utility, used

    def _build_memory_text(
        self,
        *,
        prompt_for_llm: str,
        memory_context: str,
        profile: str,
        token_budget: int,
        memory_blend_requested: bool,
        top_k_override: Optional[int] = None,
    ) -> Tuple[str, float, int]:
        if not memory_context:
            return "", 0.0, 0
        utility = self._utility_score(prompt_for_llm, memory_context, "memory")
        threshold = 0.2 if profile == "complex" else 0.45
        if memory_blend_requested:
            threshold = min(threshold, 0.15)
        if utility < threshold and not self._host._is_identity_memory_query(prompt_for_llm):
            return "", utility, 0

        lines = self._host._extract_memory_lines_from_context(memory_context)
        if not lines:
            return "", utility, 0
        top_k = int(top_k_override) if top_k_override is not None else self._env_int(
            "ASSISTANT_MEMORY_TOP_K",
            8 if profile == "complex" else 4,
            2,
            20,
        )
        top_k = max(1, min(top_k, 20))
        ranked = sorted(
            lines,
            key=lambda line: self._utility_score(prompt_for_llm, line, "memory_line"),
            reverse=True,
        )[:top_k]
        body = self._summarize_units_to_budget(
            prompt_for_llm=prompt_for_llm,
            units=[f"- {line}" for line in ranked],
            token_budget=max(20, token_budget),
        )
        if not body:
            return "", utility, 0
        used = len([ln for ln in body.splitlines() if ln.strip().startswith("- ")])
        return "Long-term memory snippets:\n" + body, utility, used

    def _build_section_text(
        self,
        *,
        lines: List[str],
        concerns_seen: Set[str],
        dedupe_seen: Set[str],
    ) -> str:
        kept: List[str] = []
        for raw in lines:
            text = str(raw or "").strip()
            if not text:
                continue
            normalized = re.sub(r"\s+", " ", text).strip().lower()
            if normalized in dedupe_seen:
                continue
            concern = self._concern_key(normalized)
            if concern and concern in concerns_seen:
                continue
            dedupe_seen.add(normalized)
            if concern:
                concerns_seen.add(concern)
            kept.append(text)
        return "\n".join(kept).strip()

    def _concern_key(self, text: str) -> Optional[str]:
        concern_patterns: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
            ("question_limit", ("ask at most", "one gentle question", "one question max", "question max")),
            ("concise", ("concise", "minimal", "2-5 sentences", "short_acknowledgment", "brief")),
            ("pacing", ("slower, more considered", "direct and efficient", "[pacing]")),
            ("attachment_priority", ("attached-file context", "attached content", "base your answer primarily")),
            ("support_tone", ("emotional support", "supportive", "warm, concise, and grounded")),
            ("memory_use", ("long-term memory", "memory snippets", "from memory")),
        )
        for key, patterns in concern_patterns:
            if any(p in text for p in patterns):
                return key
        return None

    def _estimate_tokens(self, text: str) -> int:
        return max(1, int(len(str(text or "")) / 4))

    def _summarize_to_token_budget(
        self,
        *,
        prompt_for_llm: str,
        text: str,
        token_budget: int,
        section: str,
    ) -> str:
        if self._estimate_tokens(text) <= token_budget:
            return text
        units = [line.strip() for line in text.splitlines() if line.strip()]
        reduced = self._summarize_units_to_budget(
            prompt_for_llm=prompt_for_llm,
            units=units,
            token_budget=token_budget,
        )
        if not reduced:
            return ""
        return f"{reduced}\n[Summarized {section} section to fit prompt budget.]"

    def _summarize_units_to_budget(
        self,
        *,
        prompt_for_llm: str,
        units: List[str],
        token_budget: int,
    ) -> str:
        if not units or token_budget <= 0:
            return ""
        scored = sorted(
            units,
            key=lambda unit: self._utility_score(prompt_for_llm, unit, "unit"),
            reverse=True,
        )
        picked: List[str] = []
        used = 0
        for unit in scored:
            t = self._estimate_tokens(unit)
            if used + t > token_budget:
                continue
            picked.append(unit)
            used += t
        if not picked:
            return ""
        return "\n".join(picked).strip()

    def _utility_score(self, prompt: str, text: str, kind: str) -> float:
        prompt_terms = self._keywords(prompt)
        text_terms = self._keywords(text)
        if not text_terms:
            return 0.0
        overlap = len(prompt_terms.intersection(text_terms))
        overlap_score = float(overlap) / float(max(1, len(prompt_terms)))

        lower_prompt = (prompt or "").lower()
        bias = 0.0
        if kind.startswith("attachment"):
            if any(k in lower_prompt for k in ("file", "attached", "document", "pdf", "report", "situation")):
                bias += 0.2
        if kind.startswith("memory"):
            if any(k in lower_prompt for k in ("remember", "memory", "before", "earlier", "who am i", "my name")):
                bias += 0.2
        size_penalty = min(0.15, len(text) / 20000.0)
        return max(0.0, min(1.0, overlap_score + bias - size_penalty))

    def _keywords(self, text: str) -> Set[str]:
        words = re.findall(r"[a-zA-Z0-9']+", (text or "").lower())
        out: Set[str] = set()
        for w in words:
            if len(w) < 3 or w in self._STOP_WORDS:
                continue
            out.add(w)
            if len(out) >= 48:
                break
        return out

    def _split_file_blocks(self, file_context: str) -> List[str]:
        blocks: List[str] = []
        current: List[str] = []
        for line in (file_context or "").splitlines():
            if line.startswith("File context:") and current:
                blocks.append("\n".join(current).strip())
                current = [line]
            else:
                current.append(line)
        if current:
            blocks.append("\n".join(current).strip())
        return [b for b in blocks if b.strip()]

    @staticmethod
    def _env_int(name: str, default: int, min_value: int, max_value: int) -> int:
        raw = os.getenv(name)
        if raw is None or not str(raw).strip():
            return default
        try:
            value = int(str(raw).strip())
        except Exception:
            return default
        return max(min_value, min(max_value, value))
