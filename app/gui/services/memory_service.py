from __future__ import annotations

import json
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.database import AssistantMemory, get_sync_session


class MemoryService:
    def __init__(self, host: Any) -> None:
        self._host = host

    def list_assistant_memory(
        self,
        limit: int = 200,
        search: str = "",
        role: Optional[str] = None,
        source: Optional[str] = None,
        memory_kind: Optional[str] = None,
        category: Optional[str] = None,
    ) -> Dict[str, Any]:
        h = self._host
        safe_limit = max(1, min(int(limit), 1000))
        clean_search = (search or "").strip()
        clean_role = (role or "").strip().lower()
        clean_source = (source or "").strip().lower()
        clean_kind = (memory_kind or "").strip().lower()
        clean_category = re.sub(r"[^a-z0-9_]+", "_", (category or "").strip().lower()).strip("_")

        if clean_role and clean_role not in ("user", "assistant", "system"):
            raise ValueError("role must be one of: user, assistant, system")
        if clean_source and clean_source not in h.MEMORY_SOURCE_VALUES:
            raise ValueError("source must be one of: gui, voice, memory")
        if clean_kind and clean_kind not in h.MEMORY_KIND_VALUES:
            raise ValueError("memory_kind must be one of: chat, fact, summary")

        if not h._assistant_memory_enabled:
            rows = h._recent_history_from_memory(limit=safe_limit)
            filtered: List[Dict[str, Any]] = []
            for idx, row in enumerate(reversed(rows), start=1):
                row_role = str(row.get("role", "")).strip().lower()
                row_source = h._normalize_memory_source(row.get("source", "gui"))
                row_content = str(row.get("content", ""))
                row_kind = "chat"
                row_categories = h._categorize_text(row_content) if row_role == "user" else []
                if clean_role and row_role != clean_role:
                    continue
                if clean_source and row_source != clean_source:
                    continue
                if clean_kind and row_kind != clean_kind:
                    continue
                if clean_category and clean_category not in row_categories:
                    continue
                if clean_search and clean_search.lower() not in row_content.lower():
                    continue
                filtered.append(
                    {
                        "id": None,
                        "local_id": idx,
                        "role": row_role,
                        "source": row_source,
                        "memory_kind": row_kind,
                        "categories": row_categories,
                        "summary_key": "",
                        "importance": 0,
                        "content": row_content,
                        "preview": row_content[:220],
                        "created_at": str(row.get("timestamp", "")),
                        "timestamp": str(row.get("timestamp", "")),
                        "mentioned_dates": h._extract_mentioned_dates(row_content),
                        "first_seen": "",
                        "last_seen": "",
                        "metadata": {"source": row_source, "memory_kind": row_kind, "categories": row_categories},
                    }
                )
            return {"items": filtered, "count": len(filtered), "persistent": False}

        snapshot = h._get_memory_cache_snapshot()
        fact_seen: Dict[str, Dict[str, datetime]] = {}
        for row in snapshot:
            row_kind = h._normalize_memory_kind(row.get("memory_kind", "chat"))
            if row_kind != "fact":
                continue
            content = h._collapse_text(str(row.get("content", "")))
            if not content:
                continue
            norm = re.sub(r"\s+", " ", content.lower())
            ts = h._parse_datetime(row.get("timestamp")) or h._parse_datetime(
                (row.get("metadata") or {}).get("timestamp") if isinstance(row.get("metadata"), dict) else None
            )
            if ts is None:
                ts = row.get("created_at") if isinstance(row.get("created_at"), datetime) else None
            if ts is None:
                continue
            if norm not in fact_seen:
                fact_seen[norm] = {"first": ts, "last": ts}
            else:
                fact_seen[norm]["first"] = min(fact_seen[norm]["first"], ts)
                fact_seen[norm]["last"] = max(fact_seen[norm]["last"], ts)

        rows = list(reversed(snapshot))
        items: List[Dict[str, Any]] = []
        for row in rows:
            row_role = str(row.get("role", "")).strip().lower()
            row_source = h._normalize_memory_source(row.get("source", "gui"))
            row_kind = h._normalize_memory_kind(row.get("memory_kind", "chat"))
            row_categories = h._normalize_memory_categories(row.get("categories", []))
            row_content = str(row.get("content", "")).strip()
            if row_role not in ("user", "assistant", "system") or not row_content:
                continue
            if clean_role and row_role != clean_role:
                continue
            if clean_source and row_source != clean_source:
                continue
            if clean_kind and row_kind != clean_kind:
                continue
            if clean_category and clean_category not in row_categories:
                continue
            if clean_search and clean_search.lower() not in row_content.lower():
                continue
            created_at = row.get("created_at")
            ts = h._parse_datetime(row.get("timestamp")) or h._parse_datetime(
                (row.get("metadata") or {}).get("timestamp") if isinstance(row.get("metadata"), dict) else None
            )
            if ts is None:
                ts = created_at if isinstance(created_at, datetime) else None
            timestamp_str = h._format_datetime(ts)
            mentioned_dates = row.get("mentioned_dates")
            if not isinstance(mentioned_dates, list):
                mentioned_dates = (
                    (row.get("metadata") or {}).get("mentioned_dates") if isinstance(row.get("metadata"), dict) else []
                )
            if not isinstance(mentioned_dates, list):
                mentioned_dates = []
            if not mentioned_dates:
                mentioned_dates = h._extract_mentioned_dates(row_content)
            try:
                row_importance = int(row.get("importance", 0) or 0)
            except Exception:
                row_importance = 0
            first_seen = ""
            last_seen = ""
            if row_kind == "fact":
                norm = re.sub(r"\s+", " ", row_content.lower())
                seen = fact_seen.get(norm)
                if seen:
                    first_seen = h._format_datetime(seen.get("first"))
                    last_seen = h._format_datetime(seen.get("last"))
            items.append(
                {
                    "id": row.get("id"),
                    "role": row_role,
                    "source": row_source,
                    "memory_kind": row_kind,
                    "categories": row_categories,
                    "summary_key": str(row.get("summary_key", "")).strip().lower(),
                    "importance": row_importance,
                    "content": row_content,
                    "preview": row_content[:220],
                    "created_at": created_at.isoformat() if isinstance(created_at, datetime) else "",
                    "timestamp": timestamp_str,
                    "mentioned_dates": mentioned_dates,
                    "first_seen": first_seen,
                    "last_seen": last_seen,
                    "metadata": row.get("metadata") if isinstance(row.get("metadata"), dict) else {},
                }
            )
            if len(items) >= safe_limit:
                break
        return {"items": items, "count": len(items), "persistent": True}

    def delete_assistant_memory_entry(self, memory_id: int) -> Dict[str, Any]:
        h = self._host
        try:
            clean_id = int(memory_id)
        except Exception as exc:
            raise ValueError("memory_id must be an integer") from exc
        if clean_id <= 0:
            raise ValueError("memory_id must be a positive integer")
        if not h._assistant_memory_enabled:
            return {"deleted": False, "memory_id": clean_id, "persistent": False}

        session = get_sync_session()
        try:
            deleted = (
                session.query(AssistantMemory)
                .filter(
                    AssistantMemory.user_key == h._assistant_memory_user,
                    AssistantMemory.id == clean_id,
                )
                .delete(synchronize_session=False)
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            h._assistant_memory_enabled = False
            h._append_activity(f"Assistant memory delete failed: {exc}", level="error")
            return {"deleted": False, "memory_id": clean_id, "persistent": False}
        finally:
            session.close()

        if deleted:
            with h._assistant_memory_cache_lock:
                h._assistant_memory_cache = [row for row in h._assistant_memory_cache if int(row.get("id") or -1) != clean_id]
            h._delete_semantic_memory_entry_async(clean_id)
            h._refresh_last_assistant_response_from_cache()
            h._append_activity(f"Assistant memory entry deleted: #{clean_id}")
        else:
            h._append_activity(f"Assistant memory entry not found: #{clean_id}")
        return {"deleted": bool(deleted), "memory_id": clean_id, "persistent": True}

    def clear_assistant_memory(self) -> Dict[str, Any]:
        h = self._host
        if not h._assistant_memory_enabled:
            with h._assistant_memory_cache_lock:
                h._assistant_memory_cache = []
            h._clear_semantic_memory_async()
            h._assistant_last_summary_user_count = 0
            with h._onboarding_profile_lock:
                h._onboarding_profile = h._empty_onboarding_profile()
                h._onboarding_completed = False
            return {"cleared": True, "deleted_count": 0, "persistent": False}

        session = get_sync_session()
        try:
            deleted_count = (
                session.query(AssistantMemory)
                .filter(AssistantMemory.user_key == h._assistant_memory_user)
                .delete(synchronize_session=False)
            )
            session.commit()
        except Exception as exc:
            session.rollback()
            h._assistant_memory_enabled = False
            h._append_activity(f"Assistant memory clear failed: {exc}", level="error")
            return {"cleared": False, "deleted_count": 0, "persistent": False}
        finally:
            session.close()

        with h._assistant_memory_cache_lock:
            h._assistant_memory_cache = []
        with h._assistant_history_lock:
            h._assistant_history = []
        h._clear_semantic_memory_async()
        h._assistant_last_summary_user_count = 0
        with h._onboarding_profile_lock:
            h._onboarding_profile = h._empty_onboarding_profile()
            h._onboarding_completed = False
        h._refresh_last_assistant_response_from_cache()
        h._append_activity("All long-term assistant memory was deleted.")
        return {"cleared": True, "deleted_count": int(deleted_count), "persistent": True}

    def capture_memory_from_chat(self, prompt: str, persona_role: Optional[str] = None) -> Dict[str, Any]:
        h = self._host
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("Prompt is required.")
        role_hint = str(persona_role or "").strip().lower()
        if role_hint not in ("therapist", "friend", "coach", "assistant", ""):
            role_hint = "assistant"
        guidance = ""
        if role_hint == "therapist":
            guidance = "Categories: wellbeing, triggers, coping, goals."
        elif role_hint == "friend":
            guidance = "Categories: preferences, hobbies, favorites, routines."
        elif role_hint == "coach":
            guidance = "Categories: skills, goals, progress, plans."
        else:
            guidance = "Categories: preferences, bio, work, goals."
        system_context = (
            "Extract structured, concise facts about the USER from the given message.\n"
            "Return ONLY JSON array: [{\"content\":\"...\",\"categories\":[\"...\"],\"importance\":1-3}].\n"
            "Keep each fact short (<=160 chars). "
            + ("Include all details; local-only second brain. " if h._assistant_memory_unrestricted else "Avoid private secrets/credentials. ")
            + guidance
        )
        try:
            chunks: List[str] = []
            for chunk in h.local_llm.generate_response(
                clean_prompt,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 4000:
                    break
            raw = "".join(chunks).strip()
        except Exception as exc:
            return {"saved": 0, "error": str(exc)}
        match = re.search(r"\[[\s\S]*\]", raw)
        if not match and not h._assistant_memory_unrestricted:
            return {"saved": 0, "error": "Model did not return JSON array."}
        if not match and h._assistant_memory_unrestricted:
            cats = h._categorize_text(clean_prompt) or ["profile"]
            h._persist_assistant_memory(
                role="system",
                content=h._collapse_text(clean_prompt),
                source="memory",
                memory_kind="fact",
                categories=cats,
                importance=2,
                summary_key="",
            )
            h._append_activity("Captured 1 raw memory fact from chat.", level="success")
            h._emit("runtime_metrics", h.get_runtime_metrics())
            return {"saved": 1, "facts": [{"content": clean_prompt, "categories": cats, "importance": 2}], "persona_role": role_hint or "assistant"}
        snippet = match.group(0)
        try:
            data = json.loads(snippet)
        except Exception as exc:
            return {"saved": 0, "error": f"Invalid JSON: {exc}"}
        if not isinstance(data, list):
            return {"saved": 0, "error": "Expected a JSON array."}
        saved = 0
        facts: List[Dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            content = str(item.get("content", "")).strip()
            if not content:
                continue
            cats = item.get("categories", [])
            categories = h._normalize_memory_categories(cats if isinstance(cats, list) else [])
            try:
                importance = int(item.get("importance", 1) or 1)
            except Exception:
                importance = 1
            h._persist_assistant_memory(
                role="system",
                content=h._collapse_text(content),
                source="memory",
                memory_kind="fact",
                categories=categories,
                importance=max(0, importance),
                summary_key="",
            )
            saved += 1
            facts.append({"content": content, "categories": categories, "importance": max(0, importance)})
        h._append_activity(f"Captured {saved} memory facts from chat.", level="success")
        h._emit("runtime_metrics", h.get_runtime_metrics())
        return {"saved": saved, "facts": facts, "persona_role": role_hint or "assistant"}

    def start_memory_session(self, persona_role: Optional[str] = None) -> Dict[str, Any]:
        h = self._host
        role_hint = str(persona_role or "friend").strip().lower()
        if role_hint not in ("therapist", "friend", "coach"):
            role_hint = "friend"

        persona_prompts = {
            "friend": "As a close friend, ask 3 warm, casual questions to learn about my personality, interests, and daily life. Make it feel natural like catching up.",
            "therapist": "As a therapist, ask 3 gentle, supportive questions to understand my emotional well-being, stressors, and coping mechanisms. Keep it therapeutic and safe.",
            "coach": "As a life coach, ask 3 focused questions about my goals, challenges, and progress. Make them action-oriented and motivating.",
        }

        system_context = (
            "You are conducting a memory learning session. Return ONLY a JSON array with 3 questions: "
            "[{\"question\":\"...\",\"category\":\"...\",\"why_asking\":\"...\"}]\n"
            "Each question should be personal but respectful, with a category (personality, goals, wellbeing, etc.) and brief explanation of why you're asking."
        )

        try:
            chunks: List[str] = []
            for chunk in h.local_llm.generate_response(
                persona_prompts[role_hint],
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 2000:
                    break

            raw = "".join(chunks).strip()
            match = re.search(r"\[[\s\S]*\]", raw)

            fallback_questions = {
                "friend": [
                    {"question": "What's something that always makes you smile, no matter how your day is going?", "category": "joy", "why_asking": "To understand what brings you happiness"},
                    {"question": "When you have a completely free weekend, how do you usually like to spend it?", "category": "leisure", "why_asking": "To learn about your relaxation preferences"},
                    {"question": "What's a small thing that people might not notice about you, but you wish they would?", "category": "personality", "why_asking": "To understand your self-perception"},
                ],
                "therapist": [
                    {"question": "What helps you feel grounded when you're feeling overwhelmed or stressed?", "category": "coping", "why_asking": "To understand your stress management"},
                    {"question": "Can you tell me about a time when you felt really proud of how you handled a difficult situation?", "category": "resilience", "why_asking": "To identify your strengths"},
                    {"question": "What does self-care look like for you, and how often do you make time for it?", "category": "wellbeing", "why_asking": "To understand your self-care practices"},
                ],
                "coach": [
                    {"question": "What's a goal you've been thinking about lately, and what's been holding you back from starting?", "category": "goals", "why_asking": "To identify potential obstacles"},
                    {"question": "When you think about your future, what does success look like to you personally?", "category": "vision", "why_asking": "To understand your definition of success"},
                    {"question": "What's one skill you'd love to develop, and why is it important to you?", "category": "growth", "why_asking": "To identify learning priorities"},
                ],
            }

            if not match:
                questions = fallback_questions[role_hint]
            else:
                try:
                    questions = json.loads(match.group(0))
                    if not isinstance(questions, list) or len(questions) != 3:
                        questions = fallback_questions[role_hint]
                except Exception:
                    questions = fallback_questions[role_hint]

            return {
                "session_id": f"memory_session_{int(time.time())}",
                "persona": role_hint,
                "questions": questions,
                "current_question": 0,
                "status": "active",
            }

        except Exception as exc:
            return {"error": str(exc), "status": "failed"}

    def continue_memory_session(self, session_id: str, answer: str, current_question: int, persona_role: str) -> Dict[str, Any]:
        h = self._host
        if not answer.strip():
            return {"error": "Answer is required", "status": "failed"}

        try:
            system_context = (
                "Extract 1-2 key facts about the USER from this answer. Return ONLY JSON array: "
                "[{\"content\":\"...\",\"categories\":[\"...\"],\"importance\":1-3}]\n"
                "Keep facts concise (<=120 chars) and relevant to building a personal profile."
            )

            chunks: List[str] = []
            for chunk in h.local_llm.generate_response(
                answer,
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 1000:
                    break

            raw = "".join(chunks).strip()
            match = re.search(r"\[[\s\S]*\]", raw)

            saved_facts: List[str] = []
            if match:
                try:
                    facts = json.loads(match.group(0))
                    if isinstance(facts, list):
                        for fact in facts:
                            if isinstance(fact, dict) and fact.get("content"):
                                content = str(fact["content"]).strip()
                                if content:
                                    categories = fact.get("categories", ["profile"])
                                    importance = min(3, max(1, int(fact.get("importance", 2))))

                                    h._persist_assistant_memory(
                                        role="user",
                                        content=content,
                                        source="memory_session",
                                        memory_kind="fact",
                                        categories=categories if isinstance(categories, list) else ["profile"],
                                        importance=importance,
                                        summary_key="",
                                    )
                                    saved_facts.append(content)
                except Exception:
                    pass

            if not saved_facts and h._assistant_memory_unrestricted:
                h._persist_assistant_memory(
                    role="user",
                    content=h._collapse_text(answer),
                    source="memory_session",
                    memory_kind="fact",
                    categories=["profile"],
                    importance=2,
                    summary_key="",
                )
                saved_facts.append(answer[:120] + ("..." if len(answer) > 120 else ""))

            followup_prompts = {
                "friend": f"Based on this answer: \"{answer[:100]}...\", ask ONE natural follow-up question to learn more about them. Make it conversational and show genuine interest.",
                "therapist": f"Given this response: \"{answer[:100]}...\", ask ONE gentle, supportive follow-up question that encourages deeper reflection and self-awareness.",
                "coach": f"Based on this answer: \"{answer[:100]}...\", ask ONE targeted follow-up question that helps identify specific actions, timelines, or next steps.",
            }

            system_context = (
                "Return ONLY JSON: {\"question\":\"...\",\"category\":\"...\",\"why_asking\":\"...\"}\n"
                "Ask ONE thoughtful follow-up question based on their previous answer."
            )

            chunks = []
            for chunk in h.local_llm.generate_response(
                followup_prompts[persona_role],
                system_context=system_context,
                history=None,
                cancel_event=None,
            ):
                chunks.append(chunk)
                if len("".join(chunks)) > 1500:
                    break

            raw = "".join(chunks).strip()
            match = re.search(r"\{[\s\S]*\}", raw)

            if match:
                try:
                    followup = json.loads(match.group(0))
                    if isinstance(followup, dict) and followup.get("question"):
                        return {
                            "session_id": session_id,
                            "persona": persona_role,
                            "next_question": followup,
                            "current_question": current_question + 1,
                            "saved_facts": saved_facts,
                            "status": "active",
                        }
                except Exception:
                    pass

            fallback_followups = {
                "friend": {"question": "That's really interesting! Can you tell me more about what makes that special to you?", "category": "deeper", "why_asking": "To understand personal significance"},
                "therapist": {"question": "How does that experience influence the way you approach similar situations now?", "category": "reflection", "why_asking": "To understand learned patterns"},
                "coach": {"question": "What would be the first small step you'd take to move forward with this?", "category": "action", "why_asking": "To identify concrete next steps"},
            }

            return {
                "session_id": session_id,
                "persona": persona_role,
                "next_question": fallback_followups[persona_role],
                "current_question": current_question + 1,
                "saved_facts": saved_facts,
                "status": "active",
            }

        except Exception as exc:
            return {"error": str(exc), "status": "failed"}

    def end_memory_session(self, session_id: str) -> Dict[str, Any]:
        return {
            "session_id": session_id,
            "status": "ended",
            "message": "Memory learning session completed. I've learned valuable insights about you!",
        }
