"""
Context controller for assembling bounded prompt context.

This layer sits between context builders and LLM calls. It enforces a
global budget and per-section caps so context remains useful without
overloading prompts.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class ContextSection:
    key: str
    text: str
    priority: int = 50
    max_chars: Optional[int] = None
    required: bool = False


class ContextController:
    DEFAULT_TOTAL_BUDGET = 7000
    DEFAULT_MIN_SECTION_CHARS = 100
    DEFAULT_SECTION_BUDGETS: Dict[str, int] = {
        "temporal": 220,
        "persona_base": 1600,
        "persona_mode": 320,
        "onboarding": 900,
        "attachment_instruction": 520,
        "attachment_history": 520,
        "file_context": 2600,
        "constraint": 520,
        "pacing": 220,
        "memory_context": 2000,
        "decision_frame": 900,
    }

    def __init__(
        self,
        total_budget_chars: int = DEFAULT_TOTAL_BUDGET,
        min_section_chars: int = DEFAULT_MIN_SECTION_CHARS,
        section_budgets: Optional[Dict[str, int]] = None,
    ) -> None:
        self.total_budget_chars = max(600, int(total_budget_chars))
        self.min_section_chars = max(40, int(min_section_chars))
        merged = dict(self.DEFAULT_SECTION_BUDGETS)
        if isinstance(section_budgets, dict):
            for key, value in section_budgets.items():
                try:
                    parsed = int(value)
                except Exception:
                    continue
                if parsed > 0:
                    merged[str(key)] = parsed
        self.section_budgets = merged

    @staticmethod
    def _normalize_text(value: Any) -> str:
        return str(value or "").strip()

    def _truncate(self, key: str, text: str, budget: int) -> str:
        clean = self._normalize_text(text)
        if not clean:
            return ""
        if len(clean) <= budget:
            return clean
        marker = f"\n[Context truncated: {key}]"
        keep = budget - len(marker)
        if keep < 40:
            return clean[: max(0, budget)].rstrip()
        return f"{clean[:keep].rstrip()}{marker}"

    def _section_cap(self, section: ContextSection) -> int:
        if section.max_chars is not None:
            try:
                return max(80, int(section.max_chars))
            except Exception:
                pass
        default_cap = self.section_budgets.get(section.key, self.total_budget_chars)
        return max(80, int(default_cap))

    def compose(self, sections: List[ContextSection]) -> Tuple[str, Dict[str, Any]]:
        cleaned: List[ContextSection] = []
        seen: set[Tuple[str, str]] = set()
        for section in list(sections or []):
            if not isinstance(section, ContextSection):
                continue
            text = self._normalize_text(section.text)
            key = self._normalize_text(section.key) or f"section_{len(cleaned) + 1}"
            if not text:
                continue
            dedupe_key = (key, text)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            cleaned.append(
                ContextSection(
                    key=key,
                    text=text,
                    priority=int(section.priority),
                    max_chars=section.max_chars,
                    required=bool(section.required),
                )
            )

        if not cleaned:
            return "", {
                "budget": self.total_budget_chars,
                "used": 0,
                "remaining": self.total_budget_chars,
                "selected_keys": [],
                "dropped_keys": [],
                "section_count": 0,
            }

        required = sorted(
            [s for s in cleaned if s.required],
            key=lambda s: s.priority,
            reverse=True,
        )
        optional = sorted(
            [s for s in cleaned if not s.required],
            key=lambda s: s.priority,
            reverse=True,
        )

        remaining = self.total_budget_chars
        selected: List[Tuple[str, str]] = []
        dropped: List[str] = []

        for pool in (required, optional):
            for section in pool:
                if remaining <= 0:
                    dropped.append(section.key)
                    continue

                cap = min(self._section_cap(section), remaining)
                if cap < self.min_section_chars and not section.required:
                    dropped.append(section.key)
                    continue

                clipped = self._truncate(section.key, section.text, cap)
                if not clipped:
                    dropped.append(section.key)
                    continue

                selected.append((section.key, clipped))
                remaining -= len(clipped)
                if remaining > 2:
                    remaining -= 2  # join separator budget

        final_text = "\n\n".join(chunk for _, chunk in selected).strip()
        used = max(0, self.total_budget_chars - max(0, remaining))

        meta = {
            "budget": self.total_budget_chars,
            "used": used,
            "remaining": max(0, remaining),
            "selected_keys": [key for key, _ in selected],
            "dropped_keys": dropped,
            "section_count": len(cleaned),
        }
        return final_text, meta

