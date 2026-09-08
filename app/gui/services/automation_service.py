from __future__ import annotations

from typing import Any, Dict, List, Optional
import json
import os
import re
from datetime import datetime

from app.automation.dispatcher import ActionDispatcher
from app.automation.registry import clear_threshold_override, set_threshold_override

try:
    from app.automation.task_agent import TaskAgent, is_complex_task
    TASK_AGENT_AVAILABLE = True
except Exception:
    TaskAgent = None  # type: ignore[assignment,misc]
    is_complex_task = None  # type: ignore[assignment]
    TASK_AGENT_AVAILABLE = False

try:
    from app.automation.procedure_memory import ProcedureMemory
    PROCEDURE_MEMORY_AVAILABLE = True
except Exception:
    ProcedureMemory = None  # type: ignore[assignment,misc]
    PROCEDURE_MEMORY_AVAILABLE = False


class AutomationService:
    def __init__(self, host: Any) -> None:
        self._host = host

    def list_agents(self) -> Dict[str, Any]:
        h = self._host
        items = [a.to_dict() for a in h._agent_manager.list()]
        return {"agents": items, "count": len(items)}

    def delete_agent(self, agent_id: str) -> Dict[str, Any]:
        h = self._host
        ok = h._agent_manager.delete(agent_id)
        h._agent_manager.persist()
        return {"deleted": bool(ok)}

    def reorder_agents(self, order_ids: List[str]) -> Dict[str, Any]:
        h = self._host
        h._agent_manager.reorder(order_ids)
        h._agent_manager.persist()
        return {"reordered": True, "count": len(h._agent_manager.list())}

    def list_tasks(self) -> Dict[str, Any]:
        h = self._host
        return {"tasks": h._agent_manager.list_tasks(), "paused": h._agent_manager.task_paused()}

    def pause_tasks(self, paused: bool) -> Dict[str, Any]:
        h = self._host
        h._agent_manager.set_task_paused(bool(paused))
        return {"paused": h._agent_manager.task_paused()}

    def cancel_task(self, index: int) -> Dict[str, Any]:
        h = self._host
        ok = h._agent_manager.cancel_task(int(index))
        return {"canceled": bool(ok)}

    def update_task_priority(self, index: int, priority: int) -> Dict[str, Any]:
        h = self._host
        ok = h._agent_manager.update_task_priority(int(index), int(priority))
        return {"updated": bool(ok)}

    def retry_task(self, index: int) -> Dict[str, Any]:
        h = self._host
        ok = h._agent_manager.retry_task(int(index))
        return {"retried": bool(ok)}

    def run_agent(
        self,
        agent_id: str,
        prompt: str,
        allowed_tools: Optional[List[str]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        h = self._host
        return h._agent_manager.run_agent(
            agent_id,
            prompt,
            origin="manual",
            allowed_tools=allowed_tools,
            approved_plan_actions=approved_plan_actions,
        )

    def start_agent_run(
        self,
        agent_id: str,
        prompt: str,
        allowed_tools: Optional[List[str]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        h = self._host
        return h._agent_manager.start_agent_run(
            agent_id,
            prompt,
            origin="manual",
            allowed_tools=allowed_tools,
            approved_plan_actions=approved_plan_actions,
        )

    def cancel_agent_run(self, run_id: str) -> Dict[str, Any]:
        h = self._host
        return h._agent_manager.cancel_run(run_id)

    def preview_agent_plan(self, agent_id: str, prompt: str) -> Dict[str, Any]:
        h = self._host
        task_agent_ready = bool(TASK_AGENT_AVAILABLE and TaskAgent is not None)
        agent = h._agent_manager.get(agent_id)
        if agent is None:
            return {"success": False, "error": "Agent not found"}
        effective_tools = h._effective_agent_tools(agent)
        try:
            dispatcher = self._get_dispatcher()
        except Exception:
            dispatcher = None

        def llm_generator(
            prompt_text: str,
            system_context: Optional[str] = None,
            format: Optional[str] = None,
            images: Optional[List[str]] = None,
        ) -> str:
            chunks: List[str] = []
            max_chars = 6000
            try:
                sc = str(system_context or "").lower()
                pt = str(prompt_text or "").lower()
                if "return only a json" in sc or "json array" in sc or "valid json" in sc:
                    max_chars = 8000
                if "expand the outline" in pt or "markdown headings" in pt or "## key takeaways" in pt or "write a complete markdown" in pt:
                    max_chars = 16000
            except Exception:
                max_chars = 6000
            for chunk in h.ollama.generate_response(prompt_text, system_context=system_context, format=format, images=images):
                chunks.append(chunk)
                if len("".join(chunks)) > max_chars:
                    break
            return "".join(chunks).strip()

        if dispatcher is not None:
            try:
                dispatcher.set_llm_generator(llm_generator)
            except Exception:
                pass
        desktop_controller = getattr(dispatcher, "desktop", None)
        browser_state_provider = None
        if dispatcher is not None and hasattr(dispatcher, "get_browser_state_summary"):
            browser_state_provider = dispatcher.get_browser_state_summary
        proc_memory = None
        if PROCEDURE_MEMORY_AVAILABLE and ProcedureMemory is not None:
            try:
                proc_memory = ProcedureMemory()
            except Exception:
                proc_memory = None
        approval_mode = None
        cloud_pref = None
        replan_limit_cfg = None
        planning_enabled_cfg = None
        risk_override: Optional[float] = None
        try:
            ta_cfg = (agent.to_dict().get("taskAgentConfig") if hasattr(agent, "to_dict") else None) or {}
            if isinstance(ta_cfg, dict):
                planning_mode = str(ta_cfg.get("planningMode", "") or "").strip().upper()
                if planning_mode:
                    planning_enabled_cfg = True
                cloud_pref = str(ta_cfg.get("cloudPreference", "") or "").strip().lower() or None
                use_cloud = ta_cfg.get("useCloud")
                if use_cloud is False:
                    cloud_pref = "avoid"
                if ta_cfg.get("replanLimit") is not None:
                    try:
                        replan_limit_cfg = int(ta_cfg.get("replanLimit"))
                    except Exception:
                        pass
            policies = agent.policies if isinstance(getattr(agent, "policies", None), dict) else {}
            approval_mode = str(policies.get("approval_mode", "") or "").strip().lower() or None
            if policies.get("risk_threshold") is not None:
                try:
                    risk_override = float(policies.get("risk_threshold"))
                except Exception:
                    pass
        except Exception:
            pass

        prior_mode = None
        has_prior_mode = False
        if dispatcher is not None:
            try:
                prior_mode = getattr(dispatcher.governor, "mode", None)
                has_prior_mode = True
            except Exception:
                prior_mode = None
                has_prior_mode = False

        payload: Dict[str, Any] = {
            "success": False,
            "steps": [],
            "plan_actions": [],
            "source": "plan_preview",
            "goal": str(prompt or "") or str(getattr(agent, "goal", "") or ""),
            "error": "No executable plan could be generated.",
        }
        agent_snapshot = agent.to_dict()

        try:
            if approval_mode and dispatcher is not None:
                try:
                    dispatcher.governor.mode = approval_mode
                except Exception:
                    pass
            if risk_override is not None:
                try:
                    set_threshold_override(risk_override)
                except Exception:
                    pass

            combined_goal = str(prompt or "").strip() or str(getattr(agent, "goal", "") or "")
            if not combined_goal:
                payload["error"] = "Prompt or saved goal is required."
                return payload

            ctx = ""
            cm = getattr(h, "_context_manager", None)
            if cm is not None:
                try:
                    if hasattr(h, "_task_agent_context_text"):
                        ctx = h._task_agent_context_text(combined_goal, max_items=12)
                    else:
                        ctx = cm.get_context_text(goal=combined_goal, max_items=12)
                except Exception:
                    ctx = ""
            if ctx:
                combined_goal = f"{combined_goal}\n\nContext:\n{ctx}"

            plan_actions: List[Dict[str, Any]] = []
            if task_agent_ready:
                try:
                    agent_instance = TaskAgent(
                        llm_generator=llm_generator,
                        action_executor=lambda c: "",
                        desktop_controller=desktop_controller,
                        max_iterations=int(os.getenv("TASK_AGENT_MAX_ITERATIONS", "12")),
                        step_delay=float(os.getenv("TASK_AGENT_STEP_DELAY", "1.0")),
                        enable_vision=os.getenv("SECRETARY_VISION_ENABLED", "false").lower() in ("true", "1", "yes", "on"),
                        browser_state_provider=browser_state_provider,
                        governor=getattr(dispatcher, "governor", None),
                        event_emitter=lambda e, d: None,
                        procedure_memory=proc_memory,
                        planning_enabled=planning_enabled_cfg,
                        replan_limit=replan_limit_cfg,
                        allowed_tools=effective_tools or None,
                        brain=getattr(h, "brain", None),
                    )
                    if cloud_pref == "avoid":
                        try:
                            setattr(
                                agent_instance._cloud_planner,
                                "can_use_cloud_planning",
                                lambda estimated_tokens=1000: False,
                            )
                        except Exception:
                            pass
                    st = agent_instance._observe()
                    plan_actions = agent_instance._generate_plan(goal=combined_goal, state_text=st.to_prompt_context())
                except Exception:
                    plan_actions = []

            plan_actions = h._normalize_document_plan_actions(
                str(prompt or "") or str(getattr(agent, "goal", "") or ""),
                plan_actions,
                agent_like=agent,
            )
            executable_actions, _translated = h._extract_executable_plan_actions(plan_actions)
            if not executable_actions:
                plan_actions = h._synthesize_skill_plan_actions(
                    str(prompt or "") or str(getattr(agent, "goal", "") or ""),
                    agent_like=agent,
                )
                executable_actions, _translated = h._extract_executable_plan_actions(plan_actions)
            if not executable_actions:
                return payload

            steps: List[Dict[str, Any]] = []
            for idx, act in enumerate(executable_actions[:8], start=1):
                desc = str(act.get("action", "unknown") or "unknown")
                params = {k: v for k, v in act.items() if k != "action"}
                steps.append({"index": idx, "action": desc, "params": params})

            payload = {
                "success": True,
                "steps": steps,
                "plan_actions": executable_actions,
                "source": "plan_preview",
                "goal": str(prompt or "") or str(getattr(agent, "goal", "") or ""),
            }

            try:
                with h._agent_manager._lock:
                    agent.console.append({
                        "timestamp": datetime.now().strftime("%H:%M:%S"),
                        "level": "INFO",
                        "event_type": "PLAN_PREVIEW",
                        "message": f"steps={len(steps)}",
                        "metadata": {"steps": steps},
                    })
                    agent.console = agent.console[-500:]
                    agent_snapshot = agent.to_dict()
            except Exception:
                agent_snapshot = agent.to_dict()

            return payload
        finally:
            try:
                clear_threshold_override()
            except Exception:
                pass
            if dispatcher is not None and has_prior_mode:
                try:
                    dispatcher.governor.mode = prior_mode
                except Exception:
                    pass
            payload["agent"] = agent_snapshot

    def _get_dispatcher(self) -> ActionDispatcher:
        h = self._host
        if h.dispatcher is None:
            h.dispatcher = ActionDispatcher()
        if h.dispatcher is not None and hasattr(h.dispatcher, "set_host"):
            h.dispatcher.set_host(h)
        return h.dispatcher

    @staticmethod
    def _result_indicates_failure(result_text: str) -> bool:
        text = str(result_text or "").strip()
        if not text:
            return True
        try:
            if re.search(r"(?im)^\s*error\s*:", text):
                return True
            if re.search(r"(?im)^\s*denied\s*:", text) or re.search(r"(?im)^\s*denied\b", text):
                return True
            if re.search(r"(?im)^\s*unknown\s*[:\-]", text):
                return True
            if re.search(r"(?im)^\s*\[\s*action error\b", text):
                return True
            if re.search(r"(?im)^\s*failed\s*[:\-]", text):
                return True
        except re.error:
            return False
        if "permission '" in text.lower() and "not granted" in text.lower():
            return True
        if "denied by policy" in text.lower():
            return True
        return False

    def run_automation(self, action_name: str, command: Dict[str, Any], agent: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        h = self._host
        if not isinstance(command, dict):
            raise ValueError("Automation command must be an object.")

        dispatcher = self._get_dispatcher()
        prior_mode = getattr(dispatcher.governor, "mode", None)
        try:
            if isinstance(agent, dict):
                requested_tool = str(command.get("tool", "") or "").strip()
                perms = list(agent.get("permissions", []) or agent.get("tools", []) or [])
                if perms:
                    perm_map = {
                        "browser": "browser",
                        "open_app": "desktop",
                        "desktop": "desktop",
                        "n8n": "network",
                        "skill": "skill",
                        "shell": "terminal",
                        "terminal": "terminal",
                        "filesystem": "files",
                        "file": "files",
                        "messages": "messages",
                    }
                    required = perm_map.get(requested_tool or "", requested_tool or "")
                    if required not in perms:
                        return {
                            "action_name": action_name,
                            "result": f"Denied by permissions: requires '{required}'",
                            "success": False,
                            "error": f"Permission '{required}' not granted",
                        }
            if isinstance(agent, dict):
                policies = agent.get("policies") or {}
                if isinstance(policies, dict):
                    mode = str(policies.get("approval_mode", "") or "").strip().lower()
                    if mode:
                        try:
                            dispatcher.governor.mode = mode
                        except Exception:
                            pass
                    if policies.get("risk_threshold") is not None:
                        try:
                            set_threshold_override(float(policies.get("risk_threshold")))
                        except Exception:
                            try:
                                set_threshold_override(policies.get("risk_threshold"))
                            except Exception:
                                pass
            result = dispatcher.dispatch(command)
        finally:
            try:
                clear_threshold_override()
            except Exception:
                pass
            if prior_mode is not None:
                try:
                    dispatcher.governor.mode = prior_mode
                except Exception:
                    pass

        if h.event_bus is not None:
            h.event_bus.publish(
                "ACTION_EXECUTED",
                {"command": command, "result": result, "source": "electron"},
            )

        result_str = str(result or "")
        lowered = result_str.lower()
        success = not self._result_indicates_failure(result_str)
        try:
            tool = str(command.get("tool", "") or "desktop").strip()
            action = str(command.get("action", "")).strip()
            params = command.get("params")
            if params is None:
                params = command.get("arguments", {}) or {}
            if success and tool == "desktop" and action == "play_music":
                ok = dispatcher.desktop.verify_music_playing(
                    application=params.get("application"),
                    playlist=params.get("playlist"),
                    query=params.get("query"),
                )
                if ok:
                    result_str = result_str.rstrip() + " Verified."
                else:
                    result_str = result_str.rstrip() + " Verification failed."
                    success = False
        except Exception:
            pass

        if success:
            h._append_activity(f"{action_name}: {result_str}", level="success")
        else:
            h._append_activity(f"{action_name} failed: {result_str}", level="error")
            if "unknown" in lowered:
                fallback = h._ai_workaround_for_command(command)
                if fallback.get("success") and isinstance(fallback.get("command"), dict):
                    next_cmd = fallback["command"]
                    next_result = self._get_dispatcher().dispatch(next_cmd)
                    next_success = not self._result_indicates_failure(str(next_result or ""))
                    payload = {
                        "action_name": action_name,
                        "result": str(next_result or ""),
                        "success": next_success,
                        "command": next_cmd,
                        "source": fallback.get("source"),
                    }
                    h._emit("automation_result", payload)
                    try:
                        h._adapt_persona_from_automation_payload(payload)
                    except Exception:
                        pass
                    return payload

        payload = {
            "action_name": action_name,
            "result": result_str,
            "success": success,
        }
        h._emit("automation_result", payload)

        # TRIGGER MEMORY ANALYSIS: Capture structured task flow
        try:
            memory_service = getattr(h, "_memory_service", None)
            if memory_service is not None and h._assistant_memory_enabled:
                import threading
                analysis_ctx = {
                    "type": "task_execution",
                    "action": command.get("action") or action_name,
                    "params": command.get("params") or command.get("arguments") or {},
                    "success": success,
                    "result": result_str
                }
                threading.Thread(
                    target=memory_service.analyze_and_store,
                    args=(analysis_ctx,),
                    daemon=True
                ).start()
        except Exception:
            pass

        try:
            h._adapt_persona_from_automation_payload(payload)
        except Exception:
            pass
        return payload

    def run_automation_from_prompt(
        self,
        prompt: str,
        agent: Optional[Dict[str, Any]] = None,
        approved_plan_actions: Optional[List[Dict[str, Any]]] = None,
        allow_decomposition: bool = True,
    ) -> Dict[str, Any]:
        h = self._host
        _complex = bool(TASK_AGENT_AVAILABLE and (agent is not None or (is_complex_task(prompt) if is_complex_task is not None else False)))
        h._append_activity(
            f"[run_automation_from_prompt] is_complex={_complex}, prompt={prompt[:100]!r}",
            level="info",
        )
        if _complex and isinstance(approved_plan_actions, list):
            plan_actions = [dict(step) for step in approved_plan_actions if isinstance(step, dict)]
            if plan_actions:
                if any(str(step.get("action", "") or "").strip().lower() == "assistant.respond" for step in plan_actions):
                    return h._run_agent_assistant_fallback(
                        prompt=prompt,
                        agent=agent,
                        reason="approved_plan_requires_assistant",
                    )
                try:
                    h._append_activity(
                        f"[run_automation_from_prompt] executing approved plan ({len(plan_actions)} steps)",
                        level="info",
                    )
                except Exception:
                    pass
                try:
                    planned_result = h._execute_plan_actions(goal=prompt, plan_actions=plan_actions, agent=agent)
                except Exception as exc:
                    planned_result = {"success": False, "error": str(exc), "steps": [], "source": "approved_plan"}
                planned_result["source"] = "approved_plan"
                return planned_result
        if _complex and PROCEDURE_MEMORY_AVAILABLE and ProcedureMemory is not None:
            try:
                proc = ProcedureMemory()

                def _exec(cmd: Dict[str, Any]) -> str:
                    brain = getattr(h, "brain", None)
                    if brain is not None:
                        action = dict(cmd.get("params") or cmd.get("arguments") or {})
                        action_name = str(cmd.get("action") or action.pop("action", "")).strip()
                        if cmd.get("tool") and str(cmd.get("tool")).strip().lower() not in ("desktop", ""):
                            action_name = f"{cmd.get('tool')}.{action_name}"
                        action["action"] = action_name
                        decision = brain.decide_candidate(action, text=prompt, source="automation_procedure_replay")
                        if decision.status != "action":
                            return f"Error: Brain blocked candidate ({decision.status}): {decision.answer or '; '.join(decision.validation_errors)}"
                        if decision.requires_approval:
                            return f"Error: Brain approval required before {action_name}"
                    r = self.run_automation(action_name="Procedure step", command=cmd, agent=agent)
                    return str(r.get("result") or "")

                replay = proc.generalize_and_replay(goal=prompt, action_executor=_exec, event_emitter=lambda e, d: None)
            except Exception:
                replay = None
            if replay and replay.success:
                payload = {
                    "success": True,
                    "result": f"Replayed learned procedure: {replay.message}",
                    "steps": [],
                    "source": "procedure_replay",
                }
                return payload
        if _complex and allow_decomposition:
            try:
                steps = h._decompose_goal_to_subtasks(prompt)
            except Exception:
                steps = []
            if isinstance(steps, list) and len(steps) >= 2:
                try:
                    h._append_activity(
                        "[run_automation_from_prompt] executing decomposed subtasks",
                        level="info",
                    )
                except Exception:
                    pass
                try:
                    decomp_result = h._run_decomposed_goal(prompt, steps)
                except Exception as exc:
                    decomp_result = {"success": False, "error": str(exc), "steps": [], "source": "goal_decomposer"}
                if decomp_result.get("success") or len(decomp_result.get("steps") or []) > 0:
                    return decomp_result
        if _complex:
            try:
                plan_actions = h._generate_plan_actions(prompt, agent)
            except Exception:
                plan_actions = []
            if plan_actions:
                try:
                    h._append_activity(
                        "[run_automation_from_prompt] executing planned steps",
                        level="info",
                    )
                except Exception:
                    pass
                try:
                    planned_result = h._execute_plan_actions(goal=prompt, plan_actions=plan_actions, agent=agent)
                except Exception as exc:
                    planned_result = {"success": False, "error": str(exc), "steps": [], "source": "planner_executor"}
                if planned_result.get("success") or len(planned_result.get("steps") or []) > 0:
                    try:
                        h._append_activity(
                            f"[run_automation_from_prompt] planner executor returned success={planned_result.get('success')}",
                            level="info",
                        )
                    except Exception:
                        pass
                    return planned_result
        if _complex:
            try:
                h._append_activity(
                    "[run_automation_from_prompt] dispatching to _run_task_agent (agent loop)",
                    level="info",
                )
                agent_result = h._run_task_agent(prompt, agent=agent)
                if agent_result is not None:
                    if agent is not None and (not agent_result.get("success")) and not (agent_result.get("steps") or []):
                        return h._run_agent_assistant_fallback(
                            prompt=prompt,
                            agent=agent,
                            reason="task_agent_unavailable_for_goal",
                        )
                    h._append_activity(
                        f"[run_automation_from_prompt] agent returned success={agent_result.get('success')}",
                        level="info",
                    )
                    return agent_result
                h._append_activity(
                    "[run_automation_from_prompt] agent returned None — falling through to legacy",
                    level="warning",
                )
            except Exception as exc:
                h._append_activity(
                    f"[run_automation_from_prompt] agent error, falling back to legacy: {exc}",
                    level="warning",
                )

        quick_sequence = h._quick_automation_sequence(prompt)
        if quick_sequence is not None:
            h._append_activity(
                f"[run_automation_from_prompt] quick_sequence matched ({len(quick_sequence)} cmds)",
                level="info",
            )
            return h._execute_automation_sequence(
                action_name="Quick automation sequence",
                commands=quick_sequence,
                source="quick_sequence",
                goal=prompt,
                agent=agent,
            )

        quick_command = h._quick_automation_command(prompt)
        if quick_command is not None:
            try:
                preview = json.dumps(quick_command)
            except Exception:
                preview = str(quick_command)
            h._append_activity(
                f"[run_automation_from_prompt] quick_command matched: {preview[:120]}",
                level="info",
            )
            try:
                return self.run_automation(action_name="Quick automation", command=quick_command, agent=agent)
            except Exception:
                pass

        h._append_activity(
            "[run_automation_from_prompt] no quick match — falling back to LLM-generated command",
            level="info",
        )
        generated = self.generate_automation_command(prompt=prompt)
        if generated.get("success") and isinstance(generated.get("command"), dict):
            command = generated["command"]
            try:
                command = h._augment_automation_command_from_prompt(prompt, command)
            except Exception:
                pass
            result = self.run_automation(action_name=generated.get("action_name", "Automation action"), command=command, agent=agent)
            result["command"] = command
            result["source"] = generated.get("source")
            try:
                h._maybe_learn_template(prompt, command)
            except Exception:
                pass
            return result

        workaround = h._generate_automation_workaround_sequence(prompt=prompt)
        if workaround.get("success") and isinstance(workaround.get("commands"), list):
            commands = workaround.get("commands") or []
            sequence_result = h._execute_automation_sequence(
                action_name="Automation workaround sequence",
                commands=commands,
                source=str(workaround.get("source", "workaround")),
                goal=prompt,
                agent=agent,
            )
            sequence_result["commands"] = commands
            sequence_result["source"] = workaround.get("source", "workaround")
            if workaround.get("notes"):
                sequence_result["notes"] = workaround.get("notes")
            return sequence_result

        generated_clarifications = generated.get("clarifications") or []
        workaround_clarifications = workaround.get("clarifications") or []
        merged_clarifications: List[str] = []
        for item in list(generated_clarifications) + list(workaround_clarifications):
            text = str(item or "").strip()
            if text and text not in merged_clarifications:
                merged_clarifications.append(text)

        # [PHASE 5] Escalate to TaskAgent if simple OS parsing fails (Clarifications Needed)
        if TASK_AGENT_AVAILABLE and TaskAgent is not None and getattr(h, "_run_task_agent", None):
            h._append_activity(
                "[run_automation_from_prompt] Simple parsing requested clarifications. Escalating to advanced TaskAgent loop.",
                level="warning",
            )
            try:
                agent_result = h._run_task_agent(prompt, agent=agent)
                if agent_result is not None:
                    h._append_activity(f"[run_automation_from_prompt] TaskAgent escalation complete (success={agent_result.get('success')}).", level="info")
                    return agent_result
            except Exception as exc:
                h._append_activity(f"[run_automation_from_prompt] TaskAgent escalation failed: {exc}", level="error")

        if agent is not None:
            return h._run_agent_assistant_fallback(
                prompt=prompt,
                agent=agent,
                reason="automation_path_could_not_handle_goal",
            )

        return {
            "success": False,
            "command": generated.get("command"),
            "source": workaround.get("source") or generated.get("source"),
            "clarifications": merged_clarifications,
            "error": workaround.get("error") or generated.get("error") or "Unable to generate a valid automation command.",
        }

    def set_automation_policy(self, approval_mode: Optional[str] = None, risk_threshold: Optional[float] = None) -> Dict[str, Any]:
        h = self._host
        result: Dict[str, Any] = {}
        try:
            if approval_mode is not None:
                mode = str(approval_mode).strip().lower()
                os.environ["AUTOMATION_APPROVAL_MODE"] = mode
                dispatcher = self._get_dispatcher()
                try:
                    dispatcher.governor.mode = mode
                except Exception:
                    pass
                result["approval_mode"] = mode
            if risk_threshold is not None:
                try:
                    threshold_str = str(float(risk_threshold))
                except Exception:
                    threshold_str = str(risk_threshold)
                os.environ["AUTOMATION_RISK_THRESHOLD"] = threshold_str
                result["risk_threshold"] = float(os.getenv("AUTOMATION_RISK_THRESHOLD", threshold_str))
            if result:
                h._append_activity("Automation policy updated.", level="info")
                h._emit("runtime_metrics", h.get_runtime_metrics())
        except Exception as exc:
            h._append_activity(f"Automation policy update failed: {exc}", level="error")
            return {"error": str(exc)}
        return result

    def generate_automation_command(self, prompt: str) -> Dict[str, Any]:
        h = self._host
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise ValueError("Prompt is required.")

        base_error = ""
        command = None
        clarifications: List[str] = []
        source = "ollama"

        try:
            response_text = h._generate_automation_from_ollama(clean_prompt)
            command = h._parse_automation_json(response_text)
            if command is not None:
                ok, clarifications = h._validate_automation_command(command)
                if ok:
                    return {"success": True, "command": command, "source": source, "clarifications": []}
        except Exception as exc:
            base_error = str(exc)

        try:
            cloud_llm = h.cloud_llm
            if cloud_llm.is_configured():
                source = "cloud"
                response_text = h._generate_automation_from_cloud(cloud_llm, clean_prompt)
                command = h._parse_automation_json(response_text)
                if command is not None:
                    ok, clarifications = h._validate_automation_command(command)
                    if ok:
                        return {"success": True, "command": command, "source": source, "clarifications": []}
        except Exception as exc:
            if not base_error:
                base_error = str(exc)

        if not clarifications:
            clarifications = h._automation_clarifications(command)

        return {
            "success": False,
            "command": command,
            "source": source,
            "clarifications": clarifications,
            "error": base_error or "Unable to generate a valid automation command.",
        }
