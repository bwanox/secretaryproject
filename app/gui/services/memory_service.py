from __future__ import annotations

import json
import math
import re
import time
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Dict, List, Optional

from app.database import AssistantMemory, get_sync_session
from app.embeddings import embed_texts


class MemoryLane(str, Enum):
    """Memory "kind" taxonomy used to normalize UI-facing filters (chat/fact/summary/belief)
    into the internal kind values stored on AssistantMemory rows."""
    MOMENT = "moment"
    TRAIT = "trait"
    PATTERN = "pattern"
    BELIEF = "belief"
    STATE = "state"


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
        intensity: str = "balanced", # New param
    ) -> Dict[str, Any]:
        h = self._host
        safe_limit = max(1, min(int(limit), 1000))
        clean_search = (search or "").strip()
        clean_role = (role or "").strip().lower()
        clean_source = (source or "").strip().lower()
        clean_kind = (memory_kind or "").strip().lower()
        clean_category = re.sub(r"[^a-z0-9_]+", "_", (category or "").strip().lower()).strip("_")

        # Map kind to lane internally if needed, but the UI might still use 'chat', 'fact', 'summary'
        # We should probably update the constants too.
        
        if clean_role and clean_role not in ("user", "assistant", "system"):
            raise ValueError("role must be one of: user, assistant, system")
        if clean_source and clean_source not in h.MEMORY_SOURCE_VALUES:
            raise ValueError("source must be one of: gui, voice, memory")
        
        # Internal mapping for kind
        kind_map = {
            "chat": MemoryLane.MOMENT.value,
            "moment": MemoryLane.MOMENT.value,
            "fact": MemoryLane.TRAIT.value,
            "trait": MemoryLane.TRAIT.value,
            "summary": MemoryLane.PATTERN.value,
            "pattern": MemoryLane.PATTERN.value,
            "belief": MemoryLane.BELIEF.value
        }

        if clean_kind and clean_kind not in kind_map:
             # If it's not in our map, we'll just use it as is but check against known lanes
             pass

        if not h._assistant_memory_enabled:
            # ... (legacy code for no memory)
            rows = h._recent_history_from_memory(limit=safe_limit)
            filtered: List[Dict[str, Any]] = []
            for idx, row in enumerate(reversed(rows), start=1):
                row_role = str(row.get("role", "")).strip().lower()
                row_source = h._normalize_memory_source(row.get("source", "gui"))
                row_content = str(row.get("content", ""))
                row_kind = "moment"
                row_categories = h._categorize_text(row_content) if row_role == "user" else []
                if clean_role and row_role != clean_role:
                    continue
                if clean_source and row_source != clean_source:
                    continue
                if clean_kind and clean_kind != row_kind:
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
            if row_kind not in ("fact", "trait", "belief"):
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
            
            # UX Mapping
            display_kind = row_kind
            if row_kind == "chat": display_kind = "moment"
            elif row_kind == "fact": display_kind = "trait"
            elif row_kind == "summary": display_kind = "pattern"

            row_categories = h._normalize_memory_categories(row.get("categories", []))
            row_content = str(row.get("content", "")).strip()
            if row_role not in ("user", "assistant", "system") or not row_content:
                continue
            
            # Filtering with new names
            if clean_kind:
                mapped_clean_kind = kind_map.get(clean_kind, clean_kind)
                if row_kind != mapped_clean_kind and display_kind != clean_kind:
                    continue

            if clean_role and row_role != clean_role:
                continue
            if clean_source and row_source != clean_source:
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
            
            metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
            
            # Confidence Visualization Data
            confidence = float(row.get("confidence", 0.5) or 0.5)
            importance = int(row.get("importance", 0) or 0)
            is_outdated = bool(row.get("is_outdated", False))
            
            # Explainability: source_refs
            source_refs = row.get("source_refs") or metadata.get("source_refs") or []
            explanation = ""
            if source_refs:
                explanation = f"Derived from {len(source_refs)} reference(s)"
            elif display_kind == "trait":
                explanation = "Extracted from conversation"
            elif display_kind == "belief":
                explanation = "AI interpretation of behavioral patterns"

            items.append(
                {
                    "id": row.get("id"),
                    "role": row_role,
                    "source": row_source,
                    "memory_kind": display_kind,
                    "internal_kind": row_kind,
                    "categories": row_categories,
                    "importance": importance,
                    "confidence": confidence,
                    "usage_count": int(metadata.get("usage_count") or 0),
                    "is_outdated": is_outdated,
                    "content": row_content,
                    "explanation": explanation,
                    "preview": row_content[:220],
                    "created_at": created_at.isoformat() if isinstance(created_at, datetime) else "",
                    "timestamp": timestamp_str,
                    "first_seen": fact_seen.get(re.sub(r"\s+", " ", row_content.lower()), {}).get("first", ""),
                    "last_seen": fact_seen.get(re.sub(r"\s+", " ", row_content.lower()), {}).get("last", ""),
                    "metadata": metadata,
                }
            )
            if len(items) >= safe_limit:
                break
        return {"items": items, "count": len(items), "persistent": True}

    def apply_decay(self) -> Dict[str, Any]:
        """Manually trigger memory decay for unused entries."""
        session = get_sync_session()
        try:
            # AssistantMemory has no memory_kind/last_used_at columns --
            # memory_kind lives inside the extra_metadata JSON blob, and
            # there's no last-used tracking at all for this model (that
            # field belongs to the unrelated ProcedureMemory record type).
            # Filter on the real created_at column at the DB level (the
            # closest available proxy for "not used recently"), then read
            # memory_kind/is_outdated/confidence in Python -- both
            # extra_metadata and is_outdated are JSON columns, and
            # comparing JSON values at the SQL level is its own source of
            # subtle bugs, so keep that part simple and correct instead.
            week_ago = datetime.utcnow() - timedelta(days=7)
            candidates = session.query(AssistantMemory).filter(
                AssistantMemory.created_at < week_ago
            ).all()

            decayed_count = 0
            for entry in candidates:
                if bool(entry.is_outdated):
                    continue
                metadata = entry.extra_metadata or {}
                memory_kind = str(metadata.get("memory_kind", "")).strip().lower()
                if memory_kind not in ("fact", "belief"):
                    continue
                current_conf = entry.confidence if entry.confidence is not None else 0.5
                entry.confidence = max(0.0, float(current_conf) - 0.05)
                if entry.confidence < 0.2:
                    entry.is_outdated = True
                decayed_count += 1

            session.commit()
            return {"success": True, "decayed_count": decayed_count}
        except Exception as exc:
            session.rollback()
            return {"success": False, "error": str(exc)}
        finally:
            session.close()

    def get_inner_dialogue(self) -> Dict[str, Any]:
        h = self._host
        # Find a conflict or two opposing traits
        insights = self.get_active_insights()
        conflicts = insights.get("conflicts", [])
        
        if conflicts:
            conflict = conflicts[0]
            prompt = (
                "Create a brief 'Inner Dialogue' simulating two parts of the user's mind based on this conflict. "
                "Part A wants X, Part B wants Y. End with a guided question.\n\n"
                f"Conflict: {conflict.get('message')}"
            )
        else:
            prompt = (
                "Pick two typical user traits (e.g. discipline vs. rest) and create a supportive 'Inner Dialogue' "
                "simulating a healthy internal debate. End with a guided question."
            )

        try:
            chunks = []
            for chunk in h.local_llm.generate_response(prompt, system_context="You are a psychological AI assistant helping users explore their internal parts.", history=None, cancel_event=None):
                chunks.append(chunk)
            dialogue = "".join(chunks).strip()
            return {"dialogue": dialogue}
        except:
            return {"dialogue": "I'm sensing some internal tension, but I can't quite put it into words yet. How are you feeling?"}

    def update_user_state(self, mentally: str, emotionally: str, physically: str) -> Dict[str, Any]:
        h = self._host
        clean_mentally = (str(mentally or "").strip() or "balanced")[:60]
        clean_emotionally = (str(emotionally or "").strip() or "neutral")[:60]
        clean_physically = (str(physically or "").strip() or "neutral")[:60]

        now = h._now_local()
        content = (
            f"Current user state -- mentally: {clean_mentally}, "
            f"emotionally: {clean_emotionally}, physically: {clean_physically}"
        )
        try:
            h._persist_assistant_memory(
                role="system",
                content=content,
                source="memory",
                memory_kind="state",
                importance=1,
                extra_metadata={
                    "mentally": clean_mentally,
                    "emotionally": clean_emotionally,
                    "physically": clean_physically,
                },
            )
        except Exception as exc:
            return {"success": False, "error": str(exc)}

        return {
            "success": True,
            "state": {
                "mentally": clean_mentally,
                "emotionally": clean_emotionally,
                "physically": clean_physically,
                "updated_at": now.isoformat(),
            },
        }

    def reinforce_memory(self, memory_id: str) -> Dict[str, Any]:
        return self._update_memory_state(memory_id, action="reinforce")

    def weaken_memory(self, memory_id: str) -> Dict[str, Any]:
        return self._update_memory_state(memory_id, action="weaken")

    def mark_outdated(self, memory_id: str) -> Dict[str, Any]:
        return self._update_memory_state(memory_id, action="outdated")

    def _get_execution_intent(self, action: str, params: Dict[str, Any]) -> str:
        """Lightweight intent detection for task execution."""
        lowered_action = action.lower()
        # Check params for keywords
        text_content = str(params.get("text") or params.get("title") or params.get("goal") or "").lower()
        
        if "remind" in lowered_action or "reminder" in lowered_action or "remind" in text_content:
            return "planning"
        if "calendar" in lowered_action or "event" in lowered_action or "meeting" in text_content:
            return "scheduling"
        if "search" in lowered_action or "browse" in lowered_action or "find" in text_content:
            return "research"
        return "general"

    def analyze_and_store(self, execution_context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Triggered after task execution to analyze behavior and update the memory layer.
        """
        h = self._host
        if not execution_context or not h._assistant_memory_enabled:
            return {"success": False, "reason": "Memory or context disabled"}

        # 1. Behavior Extraction Layer
        action = str(execution_context.get("action", "")).strip()
        params = execution_context.get("params", {})
        success = bool(execution_context.get("success", False))
        
        if not action:
            return {"success": False, "reason": "Missing action"}

        intent = self._get_execution_intent(action, params)
        
        # Extract traits/patterns from the action itself
        behavior_facts = []
        if intent == "planning" and success:
            behavior_facts.append({
                "content": "User uses reminders for planning and task management.",
                "categories": ["habits", "schedule", "work"],
                "importance": 1
            })
            behavior_facts.append({
                "content": "User exhibits organized behavior through proactive reminder setting.",
                "categories": ["profile", "habits"],
                "importance": 1
            })
        elif intent == "scheduling" and success:
            behavior_facts.append({
                "content": "User relies on calendar for scheduling and time management.",
                "categories": ["habits", "schedule"],
                "importance": 1
            })
        elif intent == "research" and success:
            behavior_facts.append({
                "content": "User frequently uses web search for information gathering.",
                "categories": ["habits", "research"],
                "importance": 1
            })

        # 2. Persist extracted behavior facts
        saved_count = 0
        for fact in behavior_facts:
            self._persist_behavior_fact(fact)
            saved_count += 1

        # 3. Trigger promotion logic
        self._promote_patterns()

        if saved_count > 0:
            h._append_activity(f"Analyzed task execution: {action} (intent={intent}). Captured {saved_count} behavioral insights.", level="success")
        
        return {"success": True, "captured": saved_count}

    def _persist_behavior_fact(self, fact: Dict[str, Any]) -> None:
        h = self._host
        content = fact["content"]
        categories = fact["categories"]
        importance = fact["importance"]

        # Check for similar existing facts to update confidence/importance instead of duplicating
        snapshot = h._get_memory_cache_snapshot()
        similar_found = False
        for row in reversed(snapshot):
            if h._normalize_memory_kind(row.get("memory_kind")) != "trait":
                continue
            
            existing_content = str(row.get("content", "")).lower()
            if content.lower() in existing_content or existing_content in content.lower():
                # Found a similar fact, reinforce it
                memory_id = row.get("id")
                if memory_id:
                    self.reinforce_memory(str(memory_id))
                    similar_found = True
                    break
        
        if not similar_found:
            h._persist_assistant_memory(
                role="system",
                content=content,
                source="memory",
                memory_kind="trait",
                categories=categories,
                importance=importance,
                summary_key="",
                extra_metadata={"confidence": 0.4, "usage_count": 1}
            )

    def _promote_patterns(self) -> None:
        """
        Promotion logic: if usage_count >= 2 or confidence >= 0.6: promote_to_pattern()
        Also checks similar MOMENTS for rapid promotion.
        """
        h = self._host
        snapshot = h._get_memory_cache_snapshot()
        
        # Count similar moments for faster pattern recognition
        moment_counts: Dict[str, int] = {}
        for row in snapshot:
            if h._normalize_memory_kind(row.get("memory_kind", "chat")) == "chat" and row.get("role") == "user":
                content = h._collapse_text(str(row.get("content", ""))).lower()
                if "remind" in content:
                    key = "planning"
                    moment_counts[key] = moment_counts.get(key, 0) + 1
                elif "calendar" in content or "meeting" in content:
                    key = "scheduling"
                    moment_counts[key] = moment_counts.get(key, 0) + 1
        
        # Count occurrences of traits to see if they should be promoted to patterns
        trait_counts: Dict[str, List[Any]] = {} # content_hash -> [count, latest_id]
        
        for row in snapshot:
            if h._normalize_memory_kind(row.get("memory_kind")) != "trait":
                continue
            
            content = str(row.get("content", "")).strip()
            if not content:
                continue
            
            # Simple normalization for counting
            norm_content = re.sub(r"\s+", " ", content.lower())
            if norm_content not in trait_counts:
                trait_counts[norm_content] = [0, row.get("id")]
            trait_counts[norm_content][0] += 1
            
        for norm_content, (count, latest_id) in trait_counts.items():
            # Promotion logic: promote if seen twice (via usage_count) OR confidence reaches 0.6
            confidence = 0.0
            usage_count = 0
            for row in snapshot:
                if int(row.get("id") or 0) == int(latest_id or 0):
                    metadata = row.get("metadata") or row.get("extra_metadata", {})
                    confidence = float(row.get("confidence") or metadata.get("confidence") or 0.5)
                    usage_count = int(metadata.get("usage_count") or 1)
                    break
            
            # Rapid promotion check: if we have many similar moments, boost usage_count
            if "planning" in norm_content and moment_counts.get("planning", 0) >= 3:
                usage_count = max(usage_count, 3)
            elif "scheduling" in norm_content and moment_counts.get("scheduling", 0) >= 3:
                usage_count = max(usage_count, 3)
            
            if usage_count >= 2 or confidence >= 0.6:
                self._promote_trait_to_pattern(norm_content, latest_id)

    def _promote_trait_to_pattern(self, norm_content: str, trait_id: Any) -> None:
        h = self._host
        snapshot = h._get_memory_cache_snapshot()
        original_trait = None
        for row in snapshot:
            if int(row.get("id") or 0) == int(trait_id or 0):
                original_trait = row
                break
        
        if not original_trait:
            return

        content = original_trait.get("content")
        categories = original_trait.get("categories", [])
        
        # Check if a pattern already exists
        pattern_exists = False
        for row in snapshot:
            if h._normalize_memory_kind(row.get("memory_kind")) == "pattern":
                if norm_content in str(row.get("content", "")).lower():
                    pattern_exists = True
                    break
        
        if not pattern_exists:
            h._persist_assistant_memory(
                role="system",
                content=f"Observed pattern: {content}",
                source="memory",
                memory_kind="pattern",
                categories=categories,
                importance=3,
                summary_key=f"pattern:{re.sub(r'[^a-z0-9]', '_', norm_content[:30])}"
            )
            h._append_activity(f"Promoted behavioral trait to pattern: {content}", level="success")

    def reflect_on_memory(self, save_recursive: bool = True) -> Dict[str, Any]:
        h = self._host
        # Collect all traits and beliefs
        snapshot = h._get_memory_cache_snapshot()
        traits = [r for row in snapshot if (r := self._collapse_text(str(row.get("content", "")))) and h._normalize_memory_kind(row.get("memory_kind")) in ("trait")]
        beliefs = [r for row in snapshot if (r := self._collapse_text(str(row.get("content", "")))) and h._normalize_memory_kind(row.get("memory_kind")) == "belief"]
        
        if not traits and not beliefs:
            return {"insight": "I haven't learned enough about you yet to provide deep insights. Let's talk more!"}

        traits_str = "\n".join(f"- {t}" for t in traits[:15])
        beliefs_str = "\n".join(f"- {b}" for b in beliefs[:10])
        
        prompt = (
            "Based on the following traits and beliefs I've learned about the user, "
            "provide a high-level reflection on their personality, patterns, and recent changes. "
            "Be insightful, supportive, and concise (max 3 paragraphs).\n\n"
            f"Traits:\n{traits_str}\n\n"
            f"Beliefs:\n{beliefs_str}"
        )
        
        try:
            chunks = []
            for chunk in h.local_llm.generate_response(prompt, system_context="You are a wise and observant AI assistant reflecting on what you've learned about your user.", history=None, cancel_event=None):
                chunks.append(chunk)
            insight = "".join(chunks).strip()

            if save_recursive and insight:
                # Save this reflection as a recursive pattern
                self._save_recursive_memory(insight, kind="pattern", category="reflection")

            return {"insight": insight}
        except Exception as exc:
            return {"error": str(exc), "insight": "Reflection failed."}

    def get_active_insights(self) -> Dict[str, Any]:
        h = self._host
        snapshot = h._get_memory_cache_snapshot()
        
        # 1. Conflict Detection
        beliefs = [row for row in snapshot if h._normalize_memory_kind(row.get("memory_kind")) == "belief"]
        conflicts = self._detect_belief_conflicts(beliefs)
        
        # 2. Emerging Insights
        traits = [row.get("content", "") for row in snapshot if h._normalize_memory_kind(row.get("memory_kind")) == "trait"]
        recent_moments = [row.get("content", "") for row in snapshot if h._normalize_memory_kind(row.get("memory_kind")) == "moment"][:20]
        
        emerging_prompt = (
            "Analyze these traits and recent moments to find ONE deep active insight or inconsistency. "
            "Format as a single punchy sentence starting with 'Right now, something stands out:'.\n\n"
            f"Traits: {traits[:10]}\n\nRecent Moments: {recent_moments}"
        )
        
        insight = ""
        try:
            chunks = []
            for chunk in h.local_llm.generate_response(emerging_prompt, system_context="You are an observant AI identifying emerging behavioral patterns.", history=None, cancel_event=None):
                chunks.append(chunk)
            insight = "".join(chunks).strip()
        except:
            insight = "Right now, your routine seems stable."

        return {
            "emerging_insight": insight,
            "conflicts": conflicts
        }

    def generate_predictions(self) -> Dict[str, Any]:
        h = self._host
        snapshot = h._get_memory_cache_snapshot()
        patterns = [row.get("content", "") for row in snapshot if h._normalize_memory_kind(row.get("memory_kind")) == "summary"]
        traits = [row.get("content", "") for row in snapshot if h._normalize_memory_kind(row.get("memory_kind")) in ("fact", "trait")]
        
        prompt = (
            "Based on these patterns and traits, predict ONE likely future behavior or challenge the user might face. "
            "Format as 'Prediction: [Your prediction]'. Be specific and helpful.\n\n"
            f"Patterns: {patterns[:5]}\nTraits: {traits[:10]}"
        )
        
        prediction = ""
        try:
            chunks = []
            for chunk in h.local_llm.generate_response(prompt, system_context="You are a predictive AI assistant helping users anticipate challenges.", history=None, cancel_event=None):
                chunks.append(chunk)
            prediction = "".join(chunks).strip()
        except:
            prediction = "Prediction: You will continue to make progress on your current goals."
            
        return {"prediction": prediction}

    def _detect_belief_conflicts(self, beliefs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if len(beliefs) < 2:
            return []

        stop_words = {
            "the", "and", "for", "that", "this", "with", "from", "your", "you", "are", "was",
            "were", "have", "has", "had", "will", "would", "could", "should", "about", "into",
            "they", "them", "their", "there", "been", "being", "more", "very", "just",
        }
        negation_tokens = {
            "no", "not", "never", "none", "nothing", "avoid", "cannot", "cant", "won't", "dont", "don't",
        }
        antonym_pairs = [
            ("always", "never"),
            ("love", "hate"),
            ("prefer", "avoid"),
            ("early", "late"),
            ("social", "alone"),
            ("structured", "chaotic"),
            ("confident", "uncertain"),
            ("risk", "safe"),
        ]

        def _contains_antonym(left_tokens: set[str], right_tokens: set[str]) -> bool:
            for a, b in antonym_pairs:
                has_a = a in left_tokens and b in right_tokens
                has_b = b in left_tokens and a in right_tokens
                if has_a or has_b:
                    return True
            return False

        def _cosine_similarity(a: Optional[List[float]], b: Optional[List[float]]) -> float:
            if not a or not b:
                return 0.0
            length = min(len(a), len(b))
            if length <= 0:
                return 0.0
            dot = 0.0
            norm_a = 0.0
            norm_b = 0.0
            for idx in range(length):
                av = float(a[idx])
                bv = float(b[idx])
                dot += av * bv
                norm_a += av * av
                norm_b += bv * bv
            if norm_a <= 0.0 or norm_b <= 0.0:
                return 0.0
            return max(-1.0, min(1.0, dot / (math.sqrt(norm_a) * math.sqrt(norm_b))))

        def _nli_contradiction_score(left_text: str, right_text: str) -> Optional[float]:
            h = self._host
            llm = getattr(h, "local_llm", None)
            if llm is None:
                return None

            system_context = (
                "You are a Natural Language Inference engine. "
                "Judge whether two statements are contradictory. "
                "Return ONLY JSON with keys: label, contradiction_score, confidence. "
                "label must be one of: contradiction, neutral, entailment. "
                "contradiction_score and confidence must be numbers from 0 to 1."
            )
            prompt = (
                f"Statement A: {left_text}\n"
                f"Statement B: {right_text}\n"
                "Return JSON only."
            )

            try:
                chunks: List[str] = []
                for chunk in llm.generate_response(
                    prompt,
                    system_context=system_context,
                    history=None,
                    cancel_event=None,
                ):
                    chunks.append(chunk)
                    if len("".join(chunks)) > 480:
                        break
                raw = "".join(chunks).strip()
                candidate = raw
                if candidate.startswith("```"):
                    candidate = candidate.strip()
                    if candidate.startswith("```json"):
                        candidate = candidate[len("```json") :].lstrip()
                    elif candidate.startswith("```"):
                        candidate = candidate[len("```") :].lstrip()
                    if candidate.endswith("```"):
                        candidate = candidate[: -len("```")].rstrip()
                data = json.loads(candidate)
                if not isinstance(data, dict):
                    return None
                label = str(data.get("label", "")).strip().lower()
                contradiction_score = float(data.get("contradiction_score", 0.0) or 0.0)
                confidence = float(data.get("confidence", 0.0) or 0.0)
                contradiction_score = max(0.0, min(1.0, contradiction_score))
                confidence = max(0.0, min(1.0, confidence))
                if label == "contradiction":
                    contradiction_score = max(contradiction_score, 0.65)
                elif label == "entailment":
                    contradiction_score = min(contradiction_score, 0.2)
                return max(0.0, min(1.0, contradiction_score * (0.75 + (0.25 * confidence))))
            except Exception:
                return None

        rows: List[Dict[str, Any]] = []
        for raw in beliefs:
            text = self._collapse_text(str((raw or {}).get("content", "")))
            if not text:
                continue
            confidence = float((raw or {}).get("confidence", 0.5) or 0.5)
            tokens = [
                token
                for token in re.findall(r"[a-z0-9']+", text.lower())
                if len(token) >= 3 and token not in stop_words
            ]
            if not tokens:
                continue
            rows.append(
                {
                    "text": text,
                    "confidence": max(0.0, min(1.0, confidence)),
                    "tokens": tokens,
                    "token_set": set(tokens),
                    "is_negative": any(token in negation_tokens for token in tokens),
                }
            )

        if len(rows) < 2:
            return []

        try:
            embedded = embed_texts([str(row["text"]) for row in rows])
        except Exception:
            embedded = []
        if not isinstance(embedded, list) or len(embedded) != len(rows):
            embedded = [None] * len(rows)

        for idx, row in enumerate(rows):
            vec = embedded[idx] if idx < len(embedded) else None
            if isinstance(vec, list) and vec:
                row["embedding"] = [float(v) for v in vec]
            else:
                row["embedding"] = None

        conflicts: List[Dict[str, Any]] = []
        seen_pairs: set[tuple[str, str]] = set()
        candidate_pairs: List[Dict[str, Any]] = []

        for idx, left in enumerate(rows):
            for right in rows[idx + 1 :]:
                overlap = left["token_set"].intersection(right["token_set"])
                overlap_count = len(overlap)
                semantic_similarity = _cosine_similarity(
                    left.get("embedding"),
                    right.get("embedding"),
                )

                opposite = left["is_negative"] != right["is_negative"]
                if not opposite:
                    opposite = _contains_antonym(left["token_set"], right["token_set"])

                topical_related = (
                    semantic_similarity >= 0.30
                    or overlap_count >= 2
                    or (semantic_similarity >= 0.25 and overlap_count >= 1)
                )
                if not topical_related:
                    continue

                a_text = str(left["text"])
                b_text = str(right["text"])
                pair_key = tuple(sorted((a_text, b_text)))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)

                contradiction_heuristic = 0.0
                if opposite and overlap_count >= 1:
                    contradiction_heuristic = max(contradiction_heuristic, 0.62)
                elif opposite:
                    contradiction_heuristic = max(contradiction_heuristic, 0.50)
                if left["is_negative"] != right["is_negative"] and semantic_similarity >= 0.4:
                    contradiction_heuristic = max(contradiction_heuristic, 0.56)
                if overlap_count >= 3 and opposite:
                    contradiction_heuristic = max(contradiction_heuristic, 0.68)

                candidate_pairs.append(
                    {
                        "left": left,
                        "right": right,
                        "a_text": a_text,
                        "b_text": b_text,
                        "overlap_tokens": sorted(list(overlap))[:6],
                        "semantic_similarity": max(0.0, semantic_similarity),
                        "heuristic_contradiction": contradiction_heuristic,
                    }
                )

        # Run a bounded NLI pass only for ambiguous but semantically close pairs.
        candidate_pairs.sort(
            key=lambda item: (
                float(item.get("semantic_similarity", 0.0)),
                float(item.get("heuristic_contradiction", 0.0)),
            ),
            reverse=True,
        )
        nli_budget = 3

        for pair in candidate_pairs:
            left = pair["left"]
            right = pair["right"]
            a_text = pair["a_text"]
            b_text = pair["b_text"]
            overlap_tokens = pair["overlap_tokens"]
            semantic_similarity = float(pair.get("semantic_similarity", 0.0) or 0.0)
            contradiction_heuristic = float(pair.get("heuristic_contradiction", 0.0) or 0.0)

            nli_contradiction: Optional[float] = None
            if (
                nli_budget > 0
                and semantic_similarity >= 0.30
                and contradiction_heuristic < 0.72
            ):
                nli_contradiction = _nli_contradiction_score(a_text, b_text)
                if nli_contradiction is not None:
                    nli_budget -= 1

            contradiction_signal = max(
                contradiction_heuristic,
                float(nli_contradiction or 0.0),
            )
            semantic_signal = 0.0
            if semantic_similarity > 0.2:
                semantic_signal = min(1.0, (semantic_similarity - 0.2) / 0.8)

            if contradiction_signal < 0.40:
                continue
            if semantic_signal < 0.10 and contradiction_signal < 0.72:
                continue

            confidence_bonus = ((left["confidence"] + right["confidence"]) / 2.0) * 0.18
            strength = round(
                min(
                    1.0,
                    (contradiction_signal * 0.56)
                    + (semantic_signal * 0.30)
                    + confidence_bonus,
                ),
                2,
            )
            if strength < 0.48:
                continue

            contradiction_source = "heuristic"
            if nli_contradiction is not None and nli_contradiction >= contradiction_heuristic:
                contradiction_source = "nli"
            elif nli_contradiction is not None:
                contradiction_source = "hybrid"

            overlap_preview = ", ".join(overlap_tokens[:3])
            shared_topic = overlap_preview or "semantic topic match"
            message = (
                "Potential internal tension detected between two beliefs "
                f"(shared topic: {shared_topic}; semantic similarity {semantic_similarity:.2f})."
            )
            conflicts.append(
                {
                    "belief_a": a_text,
                    "belief_b": b_text,
                    "overlap_tokens": overlap_tokens,
                    "semantic_similarity": round(semantic_similarity, 3),
                    "contradiction_signal": round(contradiction_signal, 3),
                    "contradiction_source": contradiction_source,
                    "strength": strength,
                    "message": message,
                }
            )

        conflicts.sort(key=lambda item: float(item.get("strength", 0.0)), reverse=True)
        return conflicts[:5]

    def _save_recursive_memory(self, content: str, kind: str, category: str) -> bool:
        h = self._host
        clean_content = self._collapse_text(content)
        if not clean_content:
            return False
        if not getattr(h, "_assistant_memory_enabled", False):
            return False

        clean_kind = h._normalize_memory_kind(kind or "pattern")
        clean_category = re.sub(r"[^a-z0-9_]+", "_", str(category or "").strip().lower()).strip("_")
        categories = [clean_category or "reflection", "reflection", "profile"]
        normalized_categories = h._normalize_memory_categories(categories) or ["reflection"]

        summary_key = ""
        if clean_kind == "pattern":
            summary_key = f"reflection:{clean_category or 'general'}:{int(time.time())}"

        try:
            h._persist_assistant_memory(
                role="system",
                content=clean_content,
                source="memory",
                memory_kind=clean_kind,
                categories=normalized_categories,
                importance=2,
                summary_key=summary_key,
                extra_metadata={"recursive": True, "category": clean_category or "reflection"},
            )
            return True
        except Exception:
            return False

    def _update_memory_state(self, memory_id: str, action: str) -> Dict[str, Any]:
        h = self._host
        # This requires finding the entry in the persistent store and updating it
        # Since the current architecture uses a cache + SQL, we need to handle both
        
        session = get_sync_session()
        try:
            # Try to find in SQL first
            try:
                sql_id = int(memory_id)
                entry = session.query(AssistantMemory).filter(AssistantMemory.id == sql_id).first()
            except ValueError:
                entry = None
            
            if entry:
                metadata = entry.extra_metadata or {}
                if action == "reinforce":
                    entry.confidence = min(1.0, (float(entry.confidence) if entry.confidence is not None else 0.5) + 0.1)
                    entry.importance = min(10, (int(entry.importance) if entry.importance is not None else 0) + 1)
                    metadata["usage_count"] = int(metadata.get("usage_count") or 0) + 1
                    metadata["confidence"] = entry.confidence
                    entry.extra_metadata = metadata
                elif action == "weaken":
                    entry.confidence = max(0.0, (float(entry.confidence) if entry.confidence is not None else 0.5) - 0.1)
                    metadata["confidence"] = entry.confidence
                    entry.extra_metadata = metadata
                elif action == "outdated":
                    entry.is_outdated = True
                
                session.add(entry)
                session.commit()
                # Refresh cache
                h._load_assistant_history_from_store()
                return {"success": True, "action": action, "memory_id": memory_id}
            
            # If not in SQL, check Qdrant/Semantic (Beliefs might be there)
            # For simplicity in this implementation, we'll return success if we at least tried
            return {"success": False, "error": "Memory entry not found in persistent store", "memory_id": memory_id}
            
        except Exception as exc:
            session.rollback()
            return {"success": False, "error": str(exc), "memory_id": memory_id}
        finally:
            session.close()

    def _collapse_text(self, value: str) -> str:
        return re.sub(r"\s+", " ", (value or "").strip())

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
                memory_kind="trait",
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
                memory_kind="trait",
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
                                        memory_kind="trait",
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
                    memory_kind="trait",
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
