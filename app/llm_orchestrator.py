import json
import re
import threading
from typing import Any, Dict, Generator, List, Optional


class TextGenerationOrchestrator:
    """
    Orchestrator that uses the local LLM as a "Main Brain" to plan and chunk
    large text generation tasks, then delegates the actual generation to a cloud LLM.
    """

    def __init__(self, service: Any):
        self.service = service
        self.local_llm = service.local_llm
        self.cloud_llm = service.cloud_llm

    def is_large_task(self, prompt: str) -> bool:
        """Heuristic to determine if a prompt requires orchestration/chunking."""
        lower = str(prompt or "").lower()

        page_match = re.search(r"(\d+)\s*page", lower)
        if page_match:
            try:
                if int(page_match.group(1)) >= 2:
                    return True
            except ValueError:
                pass

        word_count_match = re.search(r"(\d+)\s*word", lower)
        if word_count_match:
            try:
                if int(word_count_match.group(1)) >= 1000:
                    return True
            except ValueError:
                pass

        long_form_indicators = [
            "essay",
            "thesis",
            "report",
            "article",
            "book",
            "chapter",
            "comprehensive",
            "detailed guide",
            "long-form",
        ]
        if any(ind in lower for ind in long_form_indicators) and len(lower.split()) > 10:
            if any(word in lower for word in ["write a", "create a", "make a", "generate a"]):
                return True

        return False

    def orchestrate(
        self,
        prompt: str,
        system_context: Optional[str] = None,
        history: Optional[List[Dict[str, str]]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Generator[str, None, None]:
        """
        Executes the plan-delegate-aggregate loop.
        """
        self.service._append_activity(f"[Orchestrator] Starting orchestration for: {str(prompt)[:50]}...")

        plan_system_prompt = (
            "You are the Orchestrator (Main Brain) for a high-performance AI system. "
            "Analyze the user's request and create an optimal step-by-step generation plan. "
            "Consider the requested length, depth, and complexity. "
            "Break the task into distinct logical parts so that each part fits within cloud model limits (~1000 words per part). "
            "Respond ONLY with a JSON array of strings, where each string is a clear prompt for the next part of the generation."
        )

        plan_user_prompt = f"Create a comprehensive generation plan for this request: {prompt}"

        yield "Main Brain (Local): analyzing your request and designing an execution plan...\n\n"

        try:
            plan_text = self.local_llm.generate_text(plan_user_prompt, system_context=plan_system_prompt)
            plan = self._extract_json_array(plan_text)
            if not plan:
                plan = [p.strip() for p in str(plan_text or "").split("\n") if p.strip() and len(p.split()) > 3]
        except Exception as exc:
            self.service._append_activity(f"[Orchestrator] Planning failed: {exc}", level="warning")
            plan = [prompt]

        if not plan:
            plan = [prompt]

        yield f"Plan created: {len(plan)} steps.\n\n"

        full_response_parts: List[str] = []
        plan_summary = "\n".join([f"- Part {i}: {p}" for i, p in enumerate(plan, 1)])

        for i, part_prompt in enumerate(plan, 1):
            if cancel_event and cancel_event.is_set():
                yield "\n\nOrchestrator: generation cancelled."
                return

            yield f"Step {i}/{len(plan)}: {part_prompt}\n\n"
            self.service._append_activity(f"[Orchestrator] Executing step {i}/{len(plan)}")

            context_for_cloud = (system_context or "") + "\n\n"
            context_for_cloud += "OVERALL PLAN:\n" + plan_summary + "\n\n"
            context_for_cloud += f"CURRENT TASK: You are writing Step {i} of the plan above.\n"

            if full_response_parts:
                context_for_cloud += "PREVIOUS CONTENT (for continuity):\n"
                previous_text = "\n".join(full_response_parts)
                context_for_cloud += previous_text[-2500:] if len(previous_text) > 2500 else previous_text
                context_for_cloud += "\n\nContinue the narrative naturally from where the previous content left off."

            part_chunks: List[str] = []
            try:
                for chunk in self.cloud_llm.generate_response(
                    part_prompt,
                    system_context=context_for_cloud,
                    history=history,
                    cancel_event=cancel_event,
                ):
                    part_chunks.append(chunk)
                    yield chunk

                part_text = "".join(part_chunks).strip()
                full_response_parts.append(part_text)
                yield "\n\n---\n\n"

            except Exception as exc:
                yield f"\n\nError in Step {i}: {str(exc)}.\n\n"
                self.service._append_activity(f"[Orchestrator] Error in step {i}: {exc}", level="error")
                break

        yield "Orchestrator: task completed."

    def _extract_json_array(self, text: str) -> Optional[List[str]]:
        """Safely extracts a JSON array from text."""
        try:
            start = text.find("[")
            end = text.rfind("]")
            if start != -1 and end != -1:
                json_str = text[start : end + 1]
                data = json.loads(json_str)
                if isinstance(data, list):
                    return [str(item) for item in data if str(item).strip()]
        except Exception:
            pass
        return None
