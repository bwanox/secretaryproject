import { useEffect, useRef, useState } from "react";

const defaultAgentModule = () => ({
  id: "AutomationAgent",
  name: "Automation Agent",
  taskAgentConfig: { planningMode: "AUTOMATION", useCloud: true, cloudPreference: "prefer" },
  triggers: ["manual"],
  tools: ["desktop", "browser", "skill"],
  policies: { approval_mode: "allow", risk_threshold: 0.7 },
  activeRunId: "",
  console: [],
  builderState: {
    prompt: "",
    customCommandName: "",
    customCommandJson: "",
    appName: "",
    pageUrl: "",
    searchQuery: "",
    uiCompactOverviewMode: true,
    uiPanels: { behavior: false, capabilities: false, automation: false, tools: false },
    researchMaxResults: 3,
    reportFormat: "rtf",
    reportTitle: "",
    reportOpen: true,
    reportOutputPath: "",
  },
  skills: [
    {
      id: "skill_open_app",
      name: "Open App",
      tool: "desktop",
      safe_mode: true,
      action: { kind: "direct", direct: "open_app" },
    },
    {
      id: "skill_open_page",
      name: "Open Page",
      tool: "browser",
      safe_mode: true,
      action: { kind: "direct", direct: "open_page" },
    },
    {
      id: "skill_search",
      name: "Search Web",
      tool: "browser",
      safe_mode: true,
      action: { kind: "direct", direct: "search" },
    },
  ],
});

const defaultWritingAgentModule = () => ({
  id: "WritingAgent",
  name: "Writing Agent",
  taskAgentConfig: { planningMode: "AUTOMATION", useCloud: true, cloudPreference: "prefer" },
  triggers: ["manual"],
  tools: ["browser", "desktop", "skill", "n8n"],
  policies: { approval_mode: "allow", risk_threshold: 0.6 },
  activeRunId: "",
  console: [],
  builderState: {
    prompt: "Write a clear, structured essay on {topic} with intro, body, conclusion, and a short abstract.",
    customCommandName: "",
    customCommandJson: "",
    n8n_workflow: "generate_pdf_report",
    uiCompactOverviewMode: true,
    uiPanels: { behavior: false, capabilities: false, automation: false, tools: false },
    researchMaxResults: 3,
    reportFormat: "rtf",
    reportTitle: "",
    reportOpen: true,
    reportOutputPath: "",
  },
  skills: [
    {
      id: "skill_write_essay",
      name: "Write Essay",
      tool: "skill",
      safe_mode: true,
      action: {
        kind: "automation_prompt",
        prompt:
          "Write a comprehensive essay on {topic}. Include:\n- Title\n- Abstract\n- Introduction\n- 3-5 body sections with headings\n- Conclusion\n- Key takeaways\nKeep it concise and well-structured.",
      },
    },
    {
      id: "skill_summarize_docs",
      name: "Summarize Documents",
      tool: "skill",
      safe_mode: true,
      action: {
        kind: "automation_prompt",
        prompt:
          "Summarize the provided documents into:\n- 10 bullet points of key insights\n- A 2-paragraph executive summary\n- Risks and recommendations\nIf no docs attached, ask for sources.",
      },
    },
    {
      id: "skill_generate_pdf_report",
      name: "Generate PDF Report",
      tool: "n8n",
      safe_mode: true,
      action: {
        kind: "custom_command",
        payload: JSON.stringify({
          tool: "n8n",
          action: "run_workflow",
          params: { workflow: "generate_pdf_report", data: { title: "{title}", content: "{content}" } },
        }),
      },
    },
    {
      id: "skill_weekly_report",
      name: "Weekly Report",
      tool: "skill",
      safe_mode: true,
      action: {
        kind: "automation_prompt",
        prompt:
          "Create a weekly report for {team/project} covering:\n- Highlights\n- Progress vs goals\n- Blockers\n- Next week plan\n- Action items\nFinish with a short summary paragraph.",
      },
    },
  ],
});

const createAgentModule = () => ({
  id: `Agent_${Date.now().toString(16)}_${Math.random().toString(16).slice(2)}`,
  name: "New Agent",
  taskAgentConfig: { planningMode: "AUTOMATION", useCloud: true, cloudPreference: "prefer" },
  triggers: ["manual"],
  tools: [],
  policies: { approval_mode: "allow", risk_threshold: 0.7 },
  console: [],
  builderState: {
    prompt: "",
    customCommandName: "",
    customCommandJson: "",
    appName: "",
    pageUrl: "",
    searchQuery: "",
    uiCompactOverviewMode: true,
    uiPanels: { behavior: false, capabilities: false, automation: false, tools: false },
    researchMaxResults: 3,
    reportFormat: "rtf",
    reportTitle: "",
    reportOpen: true,
    reportOutputPath: "",
  },
  skills: [],
});

function AutomationDomain({
  appName,
  setAppName,
  pageUrl,
  setPageUrl,
  searchQuery,
  setSearchQuery,
  onExecuteOpenApp,
  onExecuteOpenPage,
  onExecuteSearch,
  onExecuteOpenAppWithAgent,
  onExecuteOpenPageWithAgent,
  onExecuteSearchWithAgent,
  automationPrompt,
  setAutomationPrompt,
  automationCommandJson,
  setAutomationCommandJson,
  automationCommandName,
  setAutomationCommandName,
  automationGenerateStatus,
  automationClarifications,
  automationConsole,
  onGenerateAutomationCommand,
  onRunAutomationFromPrompt,
  onRunAutomationFromPromptWithAgent,
  onRunCustomAutomation,
  onRunCustomAutomationWithAgent,
  onSaveAgent,
  onListAgents,
  onDeleteAgent,
  onReorderAgents,
  onRunAgent,
  onCancelAgentRun,
  onPreviewAgentPlan,
  onEnqueueAgentTask,
  onRunCoordinatorPipeline,
  onRunAgentGraph,
  onGenerateAgentWorkflow,
  onListTasks,
  onPauseTasks,
  onCancelTask,
  onUpdateTaskPriority,
  onRetryTask,
  onSetAutomationPolicyAllow,
  onSetAutomationPolicyPermissive,
}) {
  const [mode, setMode] = useState(() => {
    try {
      const saved = typeof window !== "undefined" ? window.localStorage.getItem("agents.uiDefaultTab") : null;
      return saved || "use";
    } catch (_e) {
      return "use";
    }
  });
  const [agents, setAgents] = useState(() => [defaultAgentModule(), defaultWritingAgentModule()]);
  const [selectedAgentId, setSelectedAgentId] = useState("AutomationAgent");
  const [newSkillName, setNewSkillName] = useState("");
  const [newSkillKind, setNewSkillKind] = useState("automation_prompt");
  const [newSkillPayload, setNewSkillPayload] = useState("");
  const [smartBuildGoal, setSmartBuildGoal] = useState("");
  const [smartBuildBusy, setSmartBuildBusy] = useState(false);
  const [smartBuildStatus, setSmartBuildStatus] = useState("");
  const [debugMode, setDebugMode] = useState(false);
  const [improvementBusy, setImprovementBusy] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveStatus, setSaveStatus] = useState("");
  const [agentFilter, setAgentFilter] = useState("");
  const [toastStatus, setToastStatus] = useState("");
  const [draggingAgentId, setDraggingAgentId] = useState("");
  const [dragOverAgentId, setDragOverAgentId] = useState("");
  const [approvalModalOpen, setApprovalModalOpen] = useState(false);
  const [approvalPlan, setApprovalPlan] = useState(null);
  const [approvalPendingPrompt, setApprovalPendingPrompt] = useState("");
  const [approvalLoading, setApprovalLoading] = useState(false);

  const automationConsoleRef = useRef([]);
  const agentsRef = useRef([]);
  useEffect(() => {
    automationConsoleRef.current = Array.isArray(automationConsole) ? automationConsole : [];
  }, [automationConsole]);
  useEffect(() => {
    agentsRef.current = Array.isArray(agents) ? agents : [];
  }, [agents]);

  const appliedPolicyRef = useRef(false);
  useEffect(() => {
    if (appliedPolicyRef.current) return;
    appliedPolicyRef.current = true;
    try {
      if (typeof onSetAutomationPolicyAllow === "function") {
        onSetAutomationPolicyAllow();
      }
      if (typeof onSetAutomationPolicyPermissive === "function") {
        onSetAutomationPolicyPermissive();
      }
    } catch (_e) {
      // silent
    }
  }, [onSetAutomationPolicyAllow, onSetAutomationPolicyPermissive]);

  const selectedAgent = agents.find((a) => a.id === selectedAgentId) || agents[0];

  const updateAgent = (id, updater) => {
    setAgents((prev) => prev.map((agent) => (agent.id === id ? updater(agent) : agent)));
  };

  const setModeAndPersist = (next) => {
    setMode(next);
    try {
      if (typeof window !== "undefined") {
        window.localStorage.setItem("agents.uiDefaultTab", next);
      }
    } catch (_e) {
      // ignore
    }
    try {
      setBuilderState(selectedAgentId, { uiDefaultTab: next });
    } catch (_e) {
      // ignore
    }
  };

  const appendAgentConsoleEntry = (id, entry) => {
    updateAgent(id, (agent) => {
      const line = {
        timestamp: new Date().toLocaleTimeString([], { hour12: false }),
        ...(entry || {}),
      };
      const prevConsole = Array.isArray(agent.console) ? agent.console : [];
      const last = prevConsole.length > 0 ? prevConsole[prevConsole.length - 1] : null;
      if (last && last.level === line.level && last.message === line.message) {
        const bumped = {
          ...last,
          count: typeof last.count === "number" ? last.count + 1 : 2,
          timestamp: line.timestamp,
        };
        const nextConsole = prevConsole.slice(0, prevConsole.length - 1);
        nextConsole.push(bumped);
        return { ...agent, console: nextConsole.slice(-800) };
      }
      const nextConsole = [...prevConsole, line].slice(-800);
      return { ...agent, console: nextConsole };
    });
  };

  const appendAgentConsole = (id, level, message) => {
    appendAgentConsoleEntry(id, { level, message });
  };

  const appendAgentTimelineEvent = (id, event, data) => {
    const agentId = String(id || "").trim();
    if (!agentId) return;
    const runId = String(data?.run_id || "").trim();
    if (!runId) return;
    const eventSeqRaw = data?.event_seq;
    const eventSeq = typeof eventSeqRaw === "number" ? eventSeqRaw : Number(eventSeqRaw || 0);
    updateAgent(agentId, (agent) => {
      const timelineRuns = agent && typeof agent.timelineRuns === "object" && agent.timelineRuns ? agent.timelineRuns : {};
      const current = timelineRuns[runId] && typeof timelineRuns[runId] === "object" ? timelineRuns[runId] : {};
      const prevEvents = Array.isArray(current.events) ? current.events : [];
      const nextEvents = prevEvents
        .concat([{ event, data: { ...(data || {}) }, event_seq: eventSeq > 0 ? eventSeq : 0, received_at: Date.now() }])
        .slice(-400);
      const ordered = nextEvents.slice().sort((a, b) => {
        const sa = Number(a.event_seq || 0);
        const sb = Number(b.event_seq || 0);
        if (sa && sb && sa !== sb) return sa - sb;
        if (sa && !sb) return -1;
        if (!sa && sb) return 1;
        return Number(a.received_at || 0) - Number(b.received_at || 0);
      });

      let goal = String(current.goal || "").trim();
      let status = String(current.status || "").trim() || "running";
      let summary = String(current.summary || "").trim();
      let planSteps = Array.isArray(current.plan_steps) ? current.plan_steps : [];
      const stepMap = new Map();

      for (const s of planSteps) {
        const idx = Number(s.step_index || 0);
        if (!idx) continue;
        stepMap.set(idx, {
          step_index: idx,
          label: String(s.label || `Step ${idx}`),
          status: String(s.status || "pending"),
          result: String(s.result || ""),
          success: typeof s.success === "boolean" ? s.success : null,
        });
      }

      for (const evt of ordered) {
        const et = String(evt?.event || "");
        const d = evt?.data || {};
        if (et === "agent_run_started") {
          const g = String(d.goal || "").trim();
          if (g) goal = g;
          status = "running";
          continue;
        }
        if (et === "task_agent_plan_generated") {
          const plan = d.plan;
          if (Array.isArray(plan) && plan.length > 0) {
            planSteps = plan.map((p, i) => ({
              step_index: i + 1,
              label: String(p),
              status: "pending",
              result: "",
              success: null,
            }));
            stepMap.clear();
            for (const ps of planSteps) stepMap.set(ps.step_index, ps);
          }
          continue;
        }
        if (et === "task_agent_step") {
          const idx = Number(d.step_index || d.iteration || 0);
          if (!idx) continue;
          const act = String(d.action || "unknown");
          const params = d.params && typeof d.params === "object" ? JSON.stringify(d.params).slice(0, 160) : "";
          const label = `${act}${params ? ` ${params}` : ""}`.trim();
          for (const [k, v] of stepMap.entries()) {
            if (Number(k) < idx && String(v?.status || "") === "running") {
              stepMap.set(k, { ...v, status: "done" });
            }
          }
          const prev = stepMap.get(idx) || { step_index: idx };
          stepMap.set(idx, {
            ...prev,
            step_index: idx,
            label: label || prev.label || `Step ${idx}`,
            status: "running",
          });
          status = "running";
          continue;
        }
        if (et === "agent_react_step") {
          const idx = Number(d.step_index || d.iteration || 0);
          if (!idx) continue;
          const act = String(d.action || "unknown");
          const res = String(d.result || "").slice(0, 240);
          const ok = typeof d.success === "boolean" ? d.success : null;
          const prev = stepMap.get(idx) || { step_index: idx };
          stepMap.set(idx, {
            ...prev,
            step_index: idx,
            label: prev.label || act || `Step ${idx}`,
            status: ok === false ? "error" : "done",
            result: res || prev.result || "",
            success: ok,
          });
          continue;
        }
        if (et === "task_agent_done") {
          const ok = typeof d.success === "boolean" ? d.success : null;
          const s = String(d.summary || "").trim();
          if (s) summary = s;
          for (const [k, v] of stepMap.entries()) {
            const st = String(v?.status || "");
            if (st === "running") {
              stepMap.set(k, { ...v, status: ok === false ? "error" : "done", success: ok });
            }
          }
          status = ok === false ? "error" : ok === true ? "done" : status;
          continue;
        }
        if (et === "agent_run_canceled") {
          status = "canceled";
          continue;
        }
        if (et === "agent_run_done") {
          const ok = typeof d.success === "boolean" ? d.success : null;
          status = ok === false ? "error" : ok === true ? "done" : status;
          const res = String(d.result || d.error || "").trim();
          if (res) summary = res;
          continue;
        }
      }

      const steps = Array.from(stepMap.values()).sort((a, b) => Number(a.step_index || 0) - Number(b.step_index || 0));
      const nextRun = { run_id: runId, goal, status, summary, plan_steps: planSteps, steps, events: ordered.slice(-300) };

      return { ...agent, timelineRuns: { ...timelineRuns, [runId]: nextRun } };
    });
  };

  const applyAgentRuntimeFromBackend = (agentPayload) => {
    if (!agentPayload || !agentPayload.id) return;
    updateAgent(agentPayload.id, (agent) => ({
      ...agent,
      state: agentPayload.state || agent.state,
      memory: Array.isArray(agentPayload.memory) ? agentPayload.memory : agent.memory,
      short_term_memory: Array.isArray(agentPayload.short_term_memory)
        ? agentPayload.short_term_memory
        : agent.short_term_memory,
      long_term_memory: Array.isArray(agentPayload.long_term_memory)
        ? agentPayload.long_term_memory
        : agent.long_term_memory,
      procedures: Array.isArray(agentPayload.procedures) ? agentPayload.procedures : agent.procedures,
      console: Array.isArray(agentPayload.console) ? agentPayload.console : agent.console,
    }));
  };

  const appendAgentConsoleLines = (id, lines) => {
    if (!Array.isArray(lines) || lines.length === 0) return;
    updateAgent(id, (agent) => {
      const nextConsole = [...(agent.console || []), ...lines].slice(-800);
      return { ...agent, console: nextConsole };
    });
  };

  const syncSharedFromAgent = (agent) => {
    const st = agent?.builderState || {};
    setAutomationPrompt(st.prompt || "");
    setAutomationCommandName(st.customCommandName || "");
    setAutomationCommandJson(st.customCommandJson || "");
    setAppName(st.appName || "");
    setPageUrl(st.pageUrl || "");
    setSearchQuery(st.searchQuery || "");
  };

  const serializeAgentForBackend = (agent) => {
    const st = agent?.builderState || {};
    return {
      id: agent?.id,
      name: agent?.name,
      goal: agent?.goal || "",
      strategy: agent?.strategy || "",
      tools: Array.isArray(agent?.tools) ? agent.tools : [],
      policies: agent?.policies || {},
      builder_state: st || {},
      triggers: Array.isArray(agent?.triggers) ? agent.triggers : [],
      skills: Array.isArray(agent?.skills) ? agent.skills : [],
      auto_run_interval_sec: agent?.auto_run_interval_sec ?? null,
    };
  };

  const hydrateAgentFromBackend = (agent) => {
    const builderState = agent?.builder_state || agent?.builderState || {};
    return {
      id: agent?.id,
      name: agent?.name || "Agent",
      goal: agent?.goal || "",
      strategy: agent?.strategy || "",
      state: agent?.state || "idle",
      tools: Array.isArray(agent?.tools) ? agent.tools : [],
      policies: agent?.policies || {},
      triggers: Array.isArray(agent?.triggers) ? agent.triggers : ["manual"],
      skills: Array.isArray(agent?.skills) ? agent.skills : [],
      memory: Array.isArray(agent?.memory) ? agent.memory : [],
      short_term_memory: Array.isArray(agent?.short_term_memory) ? agent.short_term_memory : [],
      long_term_memory: Array.isArray(agent?.long_term_memory) ? agent.long_term_memory : [],
      procedures: Array.isArray(agent?.procedures) ? agent.procedures : [],
      console: Array.isArray(agent?.console) ? agent.console : [],
      auto_run_interval_sec: agent?.auto_run_interval_sec ?? null,
      taskAgentConfig: agent?.taskAgentConfig || { planningMode: "AUTOMATION", useCloud: true, cloudPreference: "prefer" },
      builderState: builderState || {},
    };
  };

  const selectAgent = (id) => {
    setSelectedAgentId(id);
    const agent = agents.find((a) => a.id === id);
    if (agent) {
      syncSharedFromAgent(agent);
    }
  };

  const addAgent = () => {
    const created = createAgentModule();
    setAgents((prev) => [...prev, created]);
    setSelectedAgentId(created.id);
    syncSharedFromAgent(created);
    (async () => {
      if (typeof onSaveAgent !== "function") return;
      try {
        setSaveBusy(true);
        setSaveStatus("Saving...");
        const result = await onSaveAgent(serializeAgentForBackend(created));
        applyAgentRuntimeFromBackend(result?.agent);
        appendAgentConsole(created.id, "SUCCESS", "Agent saved.");
        setSaveStatus("Saved");
        setToastStatus("Agent created");
      } catch (error) {
        appendAgentConsole(created.id, "ERROR", `Save failed: ${String(error?.message || error)}`);
        setSaveStatus("Save failed");
        setToastStatus("Agent create failed");
      } finally {
        setSaveBusy(false);
        window.setTimeout(() => setSaveStatus(""), 1500);
        window.setTimeout(() => setToastStatus(""), 1500);
      }
    })();
  };

  const renameAgent = (id, name) => {
    const trimmed = String(name || "").trim();
    if (!trimmed) return;
    updateAgent(id, (agent) => ({ ...agent, name: trimmed }));
  };

  const setBuilderState = (id, patch) => {
    updateAgent(id, (agent) => ({
      ...agent,
      builderState: { ...(agent.builderState || {}), ...(patch || {}) },
    }));
  };
  const setPanelOpen = (id, key, open) => {
    updateAgent(id, (agent) => {
      const uiPanels = { ...((agent.builderState || {}).uiPanels || {}) };
      uiPanels[key] = !!open;
      return { ...agent, builderState: { ...(agent.builderState || {}), uiPanels } };
    });
  };

  const setAgentConfig = (id, patch) => {
    updateAgent(id, (agent) => ({
      ...agent,
      taskAgentConfig: { ...(agent.taskAgentConfig || {}), ...(patch || {}) },
    }));
  };

  const setAgentPolicies = (id, patch) => {
    updateAgent(id, (agent) => ({
      ...agent,
      policies: { ...(agent.policies || {}), ...(patch || {}) },
    }));
  };

  const setAgentFields = (id, patch) => {
    updateAgent(id, (agent) => ({
      ...agent,
      ...(patch || {}),
    }));
  };

  const helpContents = {
    agent_name: { title: "Agent Name", text: "A short label for this agent, e.g., \"Writing Agent\" or \"Research Assistant\"." },
    goal: { title: "Goal", text: "What the agent should achieve overall. Used when Prompt is empty during runs." },
    strategy: { title: "Strategy", text: "How the agent should approach tasks (e.g., \"outline first, verify facts, concise writing\")." },
    prompt: { title: "Prompt", text: "Describe the specific task to run now (e.g., \"Write an essay on climate policy with sources\")." },
    templates: { title: "Templates", text: "Prefilled prompts from saved skills. Choose one to auto-fill the Prompt field." },
    console_filter_text: { title: "Console Filter Text", text: "Show only activity lines containing this text." },
    console_filter_level: { title: "Console Filter Level", text: "Show only entries of a certain level (Success, Error, Info)." },
    planning_mode: { title: "Planning Mode", text: "AUTOMATION: full planner; ASSISTANT: lightweight; LOCAL_ONLY: no cloud calls." },
    use_cloud: { title: "Cloud Planning", text: "Enable planner to use cloud LLM when preferred." },
    cloud_preference: { title: "Cloud Preference", text: "Prefer, Balanced, or Avoid cloud planning when running the agent." },
    skills_new_name: { title: "Skill Name", text: "A name for the new skill, e.g., \"Weekly Report\"." },
    skills_kind: { title: "Skill Type", text: "Prompt Skill uses text; JSON Skill defines a direct command payload." },
    skills_payload: { title: "Skill Payload", text: "Enter prompt text for Prompt Skill, or JSON command for JSON Skill." },
    n8n_workflow: { title: "Default Workflow", text: "n8n workflow name to run by default, e.g., \"generate_pdf_report\"." },
    capabilities_add_tool: { title: "Add Tool", text: "Type a tool tag (e.g., browser, desktop, n8n) and press Enter." },
    custom_command_name: { title: "Action Name", text: "Short label for your custom command, e.g., \"generate pdf\"." },
    custom_command_json: { title: "Command JSON", text: "A JSON object describing the tool/action/params to run." },
    open_app: { title: "Open App", text: "Application name to open (e.g., Google Chrome, Safari)." },
    open_page_url: { title: "Open Page URL", text: "A full URL to open (e.g., https://example.com)." },
    search_query: { title: "Search Query", text: "Keywords to search on the web (e.g., \"climate policy summary\")." },
  };

  const openHelp = (key) => {
    setBuilderState(selectedAgentId, { helpModalKey: String(key || "") });
  };
  const closeHelp = () => {
    setBuilderState(selectedAgentId, { helpModalKey: "" });
  };

  const parseCronField = (field, minVal, maxVal) => {
    const text = String(field || "").trim();
    if (!text) return null;
    const parts = text.split(",").map((p) => p.trim()).filter(Boolean);
    const out = new Set();
    for (const part of parts) {
      let base = part;
      let step = null;
      if (part.includes("/")) {
        const segs = part.split("/");
        if (segs.length !== 2) return null;
        base = String(segs[0] || "").trim();
        const stepTxt = String(segs[1] || "").trim();
        const stepNum = Number(stepTxt);
        if (!Number.isInteger(stepNum) || stepNum <= 0) return null;
        step = stepNum;
      }
      let start = minVal;
      let end = maxVal;
      if (base && base !== "*") {
        if (base.includes("-")) {
          const segs = base.split("-");
          if (segs.length !== 2) return null;
          const a = Number(String(segs[0] || "").trim());
          const b = Number(String(segs[1] || "").trim());
          if (!Number.isInteger(a) || !Number.isInteger(b)) return null;
          start = a;
          end = b;
        } else {
          const v = Number(base);
          if (!Number.isInteger(v)) return null;
          start = v;
          end = step == null ? v : maxVal;
        }
      }
      if (start < minVal || end > maxVal || start > end) return null;
      const inc = step || 1;
      for (let v = start; v <= end; v += inc) {
        if (v >= minVal && v <= maxVal) out.add(v);
      }
    }
    return out;
  };

  const validateCron = (schedule) => {
    const parts = String(schedule || "").trim().split(/\s+/).filter(Boolean);
    if (parts.length !== 5) return "Cron must have 5 fields: min hour dom mon dow";
    const mins = parseCronField(parts[0], 0, 59);
    const hrs = parseCronField(parts[1], 0, 23);
    const dom = parseCronField(parts[2], 1, 31);
    const mon = parseCronField(parts[3], 1, 12);
    const dow = parseCronField(parts[4], 0, 6);
    if (!mins || !hrs || !dom || !mon || !dow) return "Cron has an invalid field";
    return "";
  };

  const addTrigger = (trigger) => {
    updateAgent(selectedAgentId, (agent) => ({
      ...agent,
      triggers: [...(Array.isArray(agent.triggers) ? agent.triggers : []), trigger],
    }));
  };

  const removeTriggerAt = (idx) => {
    updateAgent(selectedAgentId, (agent) => ({
      ...agent,
      triggers: (Array.isArray(agent.triggers) ? agent.triggers : []).filter((_, i) => i !== idx),
    }));
  };

  const normalizeTool = (t) => String(t || "").trim().toLowerCase();
  const hasTool = (toolName) => Array.isArray(selectedAgent?.tools) && selectedAgent.tools.map(normalizeTool).includes(normalizeTool(toolName));
  const toggleTool = (toolName) => {
    const want = normalizeTool(toolName);
    updateAgent(selectedAgentId, (agent) => {
      const curr = Array.isArray(agent.tools) ? agent.tools.map(normalizeTool).filter(Boolean) : [];
      const next = curr.includes(want) ? curr.filter((x) => x !== want) : [...curr, want];
      return { ...agent, tools: next };
    });
  };

  const reorderAgents = async (fromId, toId) => {
    if (!fromId || !toId || fromId === toId) return;
    try {
      const prev = Array.isArray(agentsRef.current) ? agentsRef.current : [];
      const ids = prev.map((a) => a.id);
      const fromIdx = ids.indexOf(fromId);
      const toIdx = ids.indexOf(toId);
      if (fromIdx < 0 || toIdx < 0) return;
      const next = [...prev];
      const [moved] = next.splice(fromIdx, 1);
      next.splice(toIdx, 0, moved);
      const nextIds = next.map((a) => a.id);
      setAgents(next);
      if (typeof onReorderAgents === "function") {
        await onReorderAgents(nextIds);
      }
      setToastStatus("Reordered");
      window.setTimeout(() => setToastStatus(""), 1200);
    } catch (_e) {
      setToastStatus("Reorder failed");
      window.setTimeout(() => setToastStatus(""), 1500);
    }
  };

  const addAgentItem = (id, key, value, limit = 100) => {
    const clean = String(value || "").trim();
    if (!clean) return;
    updateAgent(id, (agent) => {
      const current = Array.isArray(agent[key]) ? agent[key] : [];
      const next = [...current, clean].slice(-limit);
      return { ...agent, [key]: next };
    });
  };

  const captureConsoleForAgent = async (agentId, label, action) => {
    const startCount = automationConsoleRef.current.length;
    appendAgentConsole(agentId, "INFO", `${label} requested`);
    try {
      return await action();
    } finally {
      const nextLines = automationConsoleRef.current.slice(startCount);
      appendAgentConsoleLines(agentId, nextLines);
    }
  };

  const loadSkillIntoBuilder = (agentId, skill) => {
    const action = skill?.action || {};
    if (action.kind === "automation_prompt") {
      setBuilderState(agentId, { prompt: action.prompt || "" });
      setAutomationPrompt(action.prompt || "");
      return;
    }
    if (action.kind === "custom_command") {
      setBuilderState(agentId, {
        customCommandName: action.commandName || "",
        customCommandJson: action.commandJson || "",
      });
      setAutomationCommandName(action.commandName || "");
      setAutomationCommandJson(action.commandJson || "");
    }
  };

  const runSkill = async (agentId, skill) => {
    const action = skill?.action || {};
    if (action.kind === "automation_prompt") {
      loadSkillIntoBuilder(agentId, skill);
      await captureConsoleForAgent(agentId, `Skill: ${skill.name}`, async () =>
        typeof onRunAutomationFromPromptWithAgent === "function" ? onRunAutomationFromPromptWithAgent(selectedAgent) : onRunAutomationFromPrompt()
      );
      return;
    }
    if (action.kind === "custom_command") {
      loadSkillIntoBuilder(agentId, skill);
      await captureConsoleForAgent(agentId, `Skill: ${skill.name}`, async () =>
        typeof onRunCustomAutomationWithAgent === "function" ? onRunCustomAutomationWithAgent(selectedAgent) : onRunCustomAutomation()
      );
      return;
    }
    if (action.kind === "direct") {
      if (action.direct === "open_app") {
        await captureConsoleForAgent(agentId, `Skill: ${skill.name}`, async () =>
          typeof onExecuteOpenAppWithAgent === "function" ? onExecuteOpenAppWithAgent(selectedAgent) : onExecuteOpenApp()
        );
        return;
      }
      if (action.direct === "open_page") {
        await captureConsoleForAgent(agentId, `Skill: ${skill.name}`, async () =>
          typeof onExecuteOpenPageWithAgent === "function" ? onExecuteOpenPageWithAgent(selectedAgent) : onExecuteOpenPage()
        );
        return;
      }
      if (action.direct === "search") {
        await captureConsoleForAgent(agentId, `Skill: ${skill.name}`, async () =>
          typeof onExecuteSearchWithAgent === "function" ? onExecuteSearchWithAgent(selectedAgent) : onExecuteSearch()
        );
      }
    }
  };

  const addSkillToAgent = (agentId) => {
    const name = String(newSkillName || "").trim();
    if (!name) return;
    const kind = String(newSkillKind || "").trim();
    const payload = String(newSkillPayload || "");
    const id = `skill_${Date.now().toString(16)}_${Math.random().toString(16).slice(2)}`;

    let action;
    if (kind === "automation_prompt") {
      action = { kind: "automation_prompt", prompt: payload || "" };
    } else if (kind === "custom_command") {
      action = { kind: "custom_command", commandName: name, commandJson: payload || "" };
    } else {
      return;
    }

    const skill = {
      id,
      name,
      tool: "automation",
      safe_mode: true,
      action,
    };

    updateAgent(agentId, (agent) => ({
      ...agent,
      skills: [...(agent.skills || []), skill].slice(-200),
    }));
    setNewSkillName("");
    setNewSkillPayload("");
  };

  const moveAgent = (id, direction) => {
    setAgents((prev) => {
      const idx = prev.findIndex((a) => a.id === id);
      if (idx < 0) return prev;
      const next = [...prev];
      if (direction === "up" && idx > 0) {
        const tmp = next[idx - 1];
        next[idx - 1] = next[idx];
        next[idx] = tmp;
      } else if (direction === "down" && idx < next.length - 1) {
        const tmp = next[idx + 1];
        next[idx + 1] = next[idx];
        next[idx] = tmp;
      }
      return next;
    });
  };

  const cloneAgent = (id) => {
    const src = agents.find((a) => a.id === id);
    if (!src) return;
    const cloned = {
      ...src,
      id: `Agent_${Date.now().toString(16)}_${Math.random().toString(16).slice(2)}`,
      name: `${src.name} Copy`,
      console: [],
    };
    setAgents((prev) => [...prev, cloned]);
    setSelectedAgentId(cloned.id);
    syncSharedFromAgent(cloned);
    (async () => {
      if (typeof onSaveAgent !== "function") return;
      try {
        setSaveBusy(true);
        setSaveStatus("Saving...");
        const result = await onSaveAgent(serializeAgentForBackend(cloned));
        applyAgentRuntimeFromBackend(result?.agent);
        appendAgentConsole(cloned.id, "SUCCESS", "Agent cloned and saved.");
        setSaveStatus("Saved");
        setToastStatus("Agent cloned");
      } catch (error) {
        appendAgentConsole(cloned.id, "ERROR", `Save failed: ${String(error?.message || error)}`);
        setSaveStatus("Save failed");
        setToastStatus("Clone failed");
      } finally {
        setSaveBusy(false);
        window.setTimeout(() => setSaveStatus(""), 1500);
        window.setTimeout(() => setToastStatus(""), 1500);
      }
    })();
  };

  useEffect(() => {
    let disposed = false;
    (async () => {
      if (typeof onListAgents === "function") {
        try {
          const remote = await onListAgents();
          let remoteAgents = Array.isArray(remote) ? remote.map(hydrateAgentFromBackend) : [];
          remoteAgents = remoteAgents.map((a) => {
            const isWriting =
              String(a?.id || "").trim() === "WritingAgent" ||
              String(a?.name || "").trim().toLowerCase() === "writing agent";
            if (isWriting && (!Array.isArray(a.skills) || a.skills.length === 0)) {
              const tpl = defaultWritingAgentModule();
              return {
                ...a,
                skills: tpl.skills,
                tools: Array.isArray(a.tools) && a.tools.length > 0 ? a.tools : tpl.tools,
                builderState: { ...(a.builderState || {}), ...(tpl.builderState || {}) },
                taskAgentConfig: { ...(a.taskAgentConfig || {}), ...(tpl.taskAgentConfig || {}) },
                policies: { ...(a.policies || {}), ...(tpl.policies || {}) },
              };
            }
            return a;
          });
          if (disposed) return;
          setAgents(() => {
            const base = defaultAgentModule();
            const writing = defaultWritingAgentModule();
            const byId = new Map();
            for (const a of remoteAgents) {
              if (a && a.id) byId.set(a.id, a);
            }
            if (!byId.has(base.id)) {
              byId.set(base.id, base);
            }
            if (!byId.has(writing.id)) {
              byId.set(writing.id, writing);
            }
            return Array.from(byId.values());
          });
          const first =
            remoteAgents.find((a) => a && a.id) ||
            defaultWritingAgentModule() ||
            defaultAgentModule();
          setSelectedAgentId(first.id);
          syncSharedFromAgent(first);
          return;
        } catch (error) {
          if (!disposed) {
            setSaveStatus("Load failed");
            window.setTimeout(() => setSaveStatus(""), 2000);
          }
        }
      }
      if (!disposed && selectedAgent) {
        syncSharedFromAgent(selectedAgent);
      }
    })();
    return () => {
      disposed = true;
    };
  }, []);

  useEffect(() => {
    const handler = async (e) => {
      const isMac = navigator.platform.toLowerCase().includes("mac");
      const mod = isMac ? e.metaKey : e.ctrlKey;
      if (!mod) return;
      const key = String(e.key || "").toLowerCase();
      if (key === "s") {
        e.preventDefault();
        if (typeof onSaveAgent === "function") {
          try {
            setSaveBusy(true);
            setSaveStatus("Saving...");
            const result = await onSaveAgent(serializeAgentForBackend(selectedAgent));
            applyAgentRuntimeFromBackend(result?.agent);
            appendAgentConsole(selectedAgentId, "SUCCESS", "Agent saved.");
            setSaveStatus("Saved");
            setToastStatus("Saved");
          } catch (error) {
            appendAgentConsole(selectedAgentId, "ERROR", `Save failed: ${String(error?.message || error)}`);
            setSaveStatus("Save failed");
            setToastStatus("Save failed");
          } finally {
            setSaveBusy(false);
            window.setTimeout(() => setSaveStatus(""), 1500);
            window.setTimeout(() => setToastStatus(""), 1500);
          }
        }
      }
      if (key === "r") {
        e.preventDefault();
        if (typeof onRunAgent === "function") {
          const stp = selectedAgent?.builderState || {};
          const promptText = stp.prompt || automationPrompt || "";
          setMode("timeline");
          setAgentFields(selectedAgentId, { state: "running" });
          const result = await onRunAgent(selectedAgentId, promptText);
          applyAgentRuntimeFromBackend(result?.agent);
          const rid = String(result?.run_id || "").trim();
          if (rid) {
            setAgentFields(selectedAgentId, { state: "running", activeRunId: rid });
            appendAgentConsole(selectedAgentId, "INFO", `Run started (${rid})`);
          }
          if (result?.success === false) {
            setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
            appendAgentConsole(selectedAgentId, "ERROR", String(result.error || "Agent run failed"));
            setToastStatus("Run failed");
          } else {
            setToastStatus("Run started");
          }
          window.setTimeout(() => setToastStatus(""), 1500);
        }
      }
      if (key === "n") {
        e.preventDefault();
        addAgent();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [addAgent, onRunAgent, onSaveAgent, selectedAgent, selectedAgentId, automationPrompt]);

  useEffect(() => {
    const api = window.secretaryApi;
    if (!api || typeof api.onEvent !== "function") {
      return undefined;
    }
    const unsubscribe = api.onEvent((payload) => {
      if (!payload || typeof payload !== "object") return;
      const { event, data } = payload;
      if (!event || !data || typeof data !== "object") return;
      const agentId = String(data.agent_id || "").trim();
      if (!agentId) return;
      const runId = String(data.run_id || "").trim();

      if (event === "agent_run_started") {
        appendAgentTimelineEvent(agentId, event, data);
        setAgentFields(agentId, { state: "running", activeRunId: runId || "" });
        appendAgentConsole(agentId, "INFO", `Run started${runId ? ` (${runId})` : ""}`);
        return;
      }
      if (event === "agent_run_cancel_requested") {
        appendAgentTimelineEvent(agentId, event, data);
        appendAgentConsole(agentId, "INFO", `Cancel requested${runId ? ` (${runId})` : ""}`);
        return;
      }
      if (event === "agent_run_canceled") {
        appendAgentTimelineEvent(agentId, event, data);
        setAgentFields(agentId, { state: "idle", activeRunId: "" });
        applyAgentRuntimeFromBackend(data.agent);
        appendAgentConsole(agentId, "INFO", `Run canceled${runId ? ` (${runId})` : ""}`);
        return;
      }
      if (event === "agent_run_done") {
        appendAgentTimelineEvent(agentId, event, data);
        const ok = Boolean(data.success);
        setAgentFields(agentId, { state: ok ? "idle" : "error", activeRunId: "" });
        applyAgentRuntimeFromBackend(data.agent);
        const msg = String(data.result || data.error || (ok ? "Run completed" : "Run failed"));
        appendAgentConsole(agentId, ok ? "SUCCESS" : "ERROR", msg);
        return;
      }

      if (event === "task_agent_started") {
        appendAgentTimelineEvent(agentId, event, data);
        appendAgentConsole(agentId, "INFO", String(data.goal || "Agent started"));
        return;
      }
      if (event === "task_agent_step") {
        appendAgentTimelineEvent(agentId, event, data);
        const iter = data.iteration ?? "?";
        const act = data.action || "unknown";
        const p = data.params ? JSON.stringify(data.params).slice(0, 160) : "";
        appendAgentConsole(agentId, "INFO", `Step ${iter}: ${act} ${p}`.trim());
        return;
      }
      if (event === "task_agent_done") {
        appendAgentTimelineEvent(agentId, event, data);
        const ok = Boolean(data.success);
        appendAgentConsole(agentId, ok ? "SUCCESS" : "ERROR", String(data.summary || "Agent done"));
        return;
      }
      if (event === "task_agent_stuck") {
        appendAgentTimelineEvent(agentId, event, data);
        appendAgentConsole(agentId, "ERROR", String(data.reason || "Agent stuck"));
        return;
      }
      if (event === "task_agent_max_iterations") {
        appendAgentTimelineEvent(agentId, event, data);
        appendAgentConsole(agentId, "ERROR", String(data.reason || "Max iterations reached"));
        return;
      }
      if (event === "task_agent_local_plan_generated" || event === "task_agent_cloud_plan_generated") {
        appendAgentTimelineEvent(agentId, event, data);
        appendAgentConsole(agentId, "INFO", `Plan generated (${Number(data.steps_count || 0) || 0} steps)`);
        return;
      }
      if (event === "task_agent_plan_generated") {
        appendAgentTimelineEvent(agentId, event, data);
        appendAgentConsole(agentId, "INFO", `Plan generated (${Number(data.steps_count || 0) || 0} steps)`);
        return;
      }
      if (event === "agent_react_step") {
        appendAgentTimelineEvent(agentId, event, data);
        const iter = data.iteration ?? "?";
        const act = data.action || "unknown";
        const ok = Boolean(data.success);
        appendAgentConsole(agentId, ok ? "SUCCESS" : "ERROR", `Step ${iter}: ${act}`.trim());
        return;
      }
      if (event === "ACTION_EXECUTED") {
        appendAgentTimelineEvent(agentId, event, data);
        const cmd = data.command || {};
        const act = cmd.action || cmd.tool || "unknown";
        const res = data.result ? String(data.result).slice(0, 160) : "";
        appendAgentConsole(agentId, "INFO", `Executed: ${act} → ${res}`.trim());
        return;
      }
    });
    return unsubscribe;
  }, []);

  if (!selectedAgent) {
    return <div className="domain" style={{ padding: "20px" }}>No agents available.</div>;
  }

  const st = selectedAgent.builderState || {};
  const selectedConsole = Array.isArray(selectedAgent.console) ? selectedAgent.console : [];
  const lastConsole = selectedConsole.length > 0 ? selectedConsole[selectedConsole.length - 1] : null;
  const recentLines = selectedConsole.slice(-5).reverse();
  const useSuggestions = [
    "Summarize this page",
    "Draft an email to the team",
    "Create weekly report",
    "Research latest AI agents",
  ];
  const collapsedAgentConsole = (() => {
    const filtered = selectedConsole.filter((line) => {
      const filterLevel = st.consoleFilterLevel || "";
      const filterText = (st.consoleFilterText || "").toLowerCase();
      const levelOk = !filterLevel || String(line.level || "").toUpperCase() === String(filterLevel).toUpperCase();
      const textOk = !filterText || String(line.message || "").toLowerCase().includes(filterText);
      return levelOk && textOk;
    });
    const out = [];
    for (let i = 0; i < filtered.length; i++) {
      const curr = filtered[i];
      const prev = out[out.length - 1];
      if (prev && prev.level === curr.level && prev.message === curr.message) {
        prev.count = (prev.count || 1) + 1;
        prev.timestamp = curr.timestamp;
      } else {
        out.push({ ...curr, count: 1 });
      }
    }
    return out;
  })();

  const showApprovalModal = async (promptText) => {
    const effectivePrompt = String(promptText || "").trim() || String(selectedAgent?.goal || "").trim();
    if (!effectivePrompt) {
      appendAgentConsole(selectedAgentId, "ERROR", "Prompt or goal is required");
      setToastStatus("Prompt or goal required");
      window.setTimeout(() => setToastStatus(""), 1200);
      return;
    }
    setApprovalLoading(true);
    try {
      const planResult = await onPreviewAgentPlan(selectedAgentId, effectivePrompt);
      applyAgentRuntimeFromBackend(planResult?.agent);
      if (planResult?.success && planResult.steps?.length > 0) {
        setApprovalPlan(planResult);
        setApprovalPendingPrompt(effectivePrompt);
        setApprovalModalOpen(true);
      } else {
        const errorMsg = planResult?.error || "Failed to generate plan preview";
        appendAgentConsole(selectedAgentId, "ERROR", errorMsg);
        setToastStatus("Plan preview failed");
        window.setTimeout(() => setToastStatus(""), 1500);
      }
    } catch (error) {
      appendAgentConsole(selectedAgentId, "ERROR", `Plan preview error: ${error.message}`);
      setToastStatus("Plan preview error");
      window.setTimeout(() => setToastStatus(""), 1500);
    } finally {
      setApprovalLoading(false);
    }
  };

  const approvePlan = async () => {
    setApprovalModalOpen(false);
    if (approvalPlan && Array.isArray(approvalPlan.steps)) {
      appendAgentConsole(selectedAgentId, "INFO", `User approved plan: executing ${approvalPlan.steps.length} steps`);
    } else {
      appendAgentConsole(selectedAgentId, "INFO", "User approved plan: executing");
    }
    setMode("timeline");
    setAgentFields(selectedAgentId, { state: "running" });
    try {
      const st = selectedAgent?.builderState || {};
      const allowedTools = st.agentRunBrowserOnly ? ["browser"] : undefined;
      const approvedActions = Array.isArray(approvalPlan?.plan_actions) ? approvalPlan.plan_actions : undefined;
      if (Array.isArray(allowedTools)) {
        appendAgentConsole(selectedAgentId, "INFO", `Tool restriction: ${allowedTools.join(", ")}`);
      }
      const result = await onRunAgent(selectedAgentId, approvalPendingPrompt, allowedTools, approvedActions);
      applyAgentRuntimeFromBackend(result?.agent);
      if (result?.success === false) {
        setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
        appendAgentConsole(selectedAgentId, "ERROR", String(result.error || "Agent run failed"));
        setToastStatus("Run failed");
      } else {
        const rid = String(result?.run_id || "").trim();
        setAgentFields(selectedAgentId, { state: "running", activeRunId: rid || "" });
        if (rid) {
          appendAgentConsole(selectedAgentId, "INFO", `Run started (${rid})`);
        } else {
          appendAgentConsole(selectedAgentId, "INFO", "Run started");
        }
        setToastStatus("Run started");
      }
    } catch (error) {
      setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
      appendAgentConsole(selectedAgentId, "ERROR", `Agent run error: ${error.message}`);
      setToastStatus("Run error");
    } finally {
      window.setTimeout(() => setToastStatus(""), 1500);
      setApprovalPlan(null);
      setApprovalPendingPrompt("");
    }
  };

  const handleSmartBuild = async () => {
    const goal = smartBuildGoal.trim();
    if (!goal) {
      setToastStatus("Goal required for smart build");
      window.setTimeout(() => setToastStatus(""), 1500);
      return;
    }
    setSmartBuildBusy(true);
    setSmartBuildStatus("Generating workflow...");
    try {
      const result = await onGenerateAgentWorkflow(goal);
      if (result.success && Array.isArray(result.sequence)) {
        // Populate the pipeline sequence from the generated workflow
        const sequence = result.sequence.map((step) => {
          const agent = agents.find((a) => a.id === step.agent_id) || agents[0];
          return `${agent.name} (${agent.id}): ${step.goal}`;
        });
        setBuilderState(selectedAgentId, { pipelineSequence: sequence });
        setSmartBuildStatus("Workflow generated!");
        setToastStatus("Smart workflow ready");
      } else {
        setSmartBuildStatus("Failed to generate workflow");
        setToastStatus("Smart build failed");
      }
    } catch (error) {
      setSmartBuildStatus("Error in smart build");
      setToastStatus("Smart build error");
    } finally {
      setSmartBuildBusy(false);
      window.setTimeout(() => {
        setSmartBuildStatus("");
        setToastStatus("");
      }, 2000);
    }
  };

  const denyPlan = () => {
    setApprovalModalOpen(false);
    appendAgentConsole(selectedAgentId, "INFO", "Agent run cancelled by user");
    setToastStatus("Run cancelled");
    window.setTimeout(() => setToastStatus(""), 1200);
    setApprovalPlan(null);
    setApprovalPendingPrompt("");
  };

  return (
    <div className="automation-domain" style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      <div
        style={{
          padding: "12px 20px",
          borderBottom: "1px solid var(--seam)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <h2 style={{ fontSize: "18px", color: "var(--amber)" }}>AGENTS</h2>
        <div style={{ display: "flex", gap: "8px" }}>
          <button
            onClick={() => setModeAndPersist("configure")}
            style={{
              border: "1px solid var(--seam)",
              padding: "6px 10px",
              color: mode === "configure" ? "var(--amber)" : "var(--body)",
              backgroundColor: mode === "configure" ? "var(--graphite)" : "transparent",
            }}
          >
            ⚙️ Configure
          </button>
          <button
            onClick={() => setModeAndPersist("use")}
            style={{
              border: "1px solid var(--seam)",
              padding: "6px 10px",
              color: mode === "use" ? "var(--amber)" : "var(--body)",
              backgroundColor: mode === "use" ? "var(--graphite)" : "transparent",
            }}
          >
            ▶️ Use
          </button>
          <button
            onClick={() => setModeAndPersist("timeline")}
            style={{
              border: "1px solid var(--seam)",
              padding: "6px 10px",
              color: mode === "timeline" ? "var(--amber)" : "var(--body)",
              backgroundColor: mode === "timeline" ? "var(--graphite)" : "transparent",
            }}
          >
            🧭 Timeline
          </button>
          <button
            onClick={() => setModeAndPersist("console")}
            style={{
              border: "1px solid var(--seam)",
              padding: "6px 10px",
              color: mode === "console" ? "var(--amber)" : "var(--body)",
              backgroundColor: mode === "console" ? "var(--graphite)" : "transparent",
            }}
          >
            📋 Console
          </button>
          <button
            onClick={() => setDebugMode(!debugMode)}
            style={{
              border: "1px solid var(--seam)",
              padding: "6px 10px",
              color: debugMode ? "var(--amber)" : "var(--dim)",
              backgroundColor: debugMode ? "var(--graphite)" : "transparent",
            }}
          >
            🐞 Debug
          </button>
        </div>
      </div>

      {mode === "configure" ? (
        <div style={{ padding: "10px 20px", borderBottom: "1px solid var(--seam)", display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: "12px" }}>
          <div>
            <div style={{ fontSize: "12px", color: "var(--dim)" }}>Goal</div>
            <input
              value={selectedAgent.goal || ""}
              onChange={(e) => setAgentFields(selectedAgentId, { goal: e.target.value })}
              style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
            />
          </div>
          <div>
            <div style={{ fontSize: "12px", color: "var(--dim)" }}>Strategy</div>
            <input
              value={selectedAgent.strategy || ""}
              onChange={(e) => setAgentFields(selectedAgentId, { strategy: e.target.value })}
              style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
            />
          </div>
          <div>
            <div style={{ fontSize: "12px", color: "var(--dim)" }}>Next run</div>
            <div style={{ fontSize: "12px", color: "var(--bright)", fontFamily: "var(--font-mono)" }}>
              {typeof selectedAgent.auto_run_interval_sec === "number" && selectedAgent.auto_run_interval_sec > 0
                ? `${Math.round(selectedAgent.auto_run_interval_sec / 60)} min interval`
                : "-"}
            </div>
            <div style={{ fontSize: "12px", color: "var(--dim)" }}>
              {lastConsole ? `Last: ${lastConsole.level} ${lastConsole.message}` : "No recent result"}
            </div>
          </div>
        </div>
      ) : null}
      <div style={{ padding: "8px 20px", borderBottom: "1px solid var(--seam)", display: "flex", alignItems: "center", gap: "16px" }}>
        <div style={{ fontSize: "12px", color: "var(--dim)" }}>Helper</div>
        <div style={{ fontSize: "12px", color: "var(--body)" }}>
          {hasTool("n8n") && !String(selectedAgent?.builderState?.n8n_workflow || "").trim()
            ? "Workflow not set (n8n)."
            : hasTool("n8n")
            ? "Workflows enabled."
            : "Consider adding n8n for workflows."}
        </div>
        <div style={{ fontSize: "12px", color: "var(--body)" }}>
          {Array.isArray(selectedAgent.triggers) && !selectedAgent.triggers.some((t) => (typeof t === "string" ? String(t).toLowerCase().includes("cron") : t?.type === "cron"))
            ? "Add a cron trigger to automate runs."
            : "Triggers OK"}
        </div>
        <div style={{ fontSize: "12px", color: "var(--body)" }}>
          {Number(selectedAgent.policies?.risk_threshold ?? 0.7) > 0.8 ? "High risk threshold; consider lowering." : "Risk threshold balanced"}
        </div>
      </div>

      <div
        style={{
          padding: "10px 20px",
          borderBottom: "1px solid var(--seam)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "12px",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
          <div style={{ fontSize: "12px", color: "var(--dim)" }}>Selected</div>
          <div style={{ fontSize: "13px", color: "var(--bright)", fontFamily: "var(--font-mono)" }}>
            {selectedAgent?.name || "-"}
          </div>
        </div>
        <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
          {saveStatus ? <div style={{ fontSize: "12px", color: "var(--dim)" }}>{saveStatus}</div> : null}
          {toastStatus ? <div style={{ fontSize: "12px", color: "var(--amber)" }}>{toastStatus}</div> : null}
          <label style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "12px", color: "var(--body)" }}>
            <input
              type="checkbox"
              checked={!!(selectedAgent?.builderState || {}).uiCompactOverviewMode}
              onChange={(e) => setBuilderState(selectedAgentId, { uiCompactOverviewMode: e.target.checked })}
            />
            Overview-only mode
          </label>
          <button
            onClick={async () => {
              if (typeof onSaveAgent !== "function") return;
              try {
                setSaveBusy(true);
                setSaveStatus("Saving...");
                const result = await onSaveAgent(serializeAgentForBackend(selectedAgent));
                applyAgentRuntimeFromBackend(result?.agent);
                appendAgentConsole(selectedAgentId, "SUCCESS", "Agent saved.");
                setSaveStatus("Saved");
                setToastStatus("Saved");
              } catch (error) {
                appendAgentConsole(selectedAgentId, "ERROR", `Save failed: ${String(error?.message || error)}`);
                setSaveStatus("Save failed");
                setToastStatus("Save failed");
              } finally {
                setSaveBusy(false);
                window.setTimeout(() => setSaveStatus(""), 1500);
                window.setTimeout(() => setToastStatus(""), 1500);
              }
            }}
            disabled={saveBusy}
            title="Save this agent configuration"
            style={{
              border: "1px solid var(--seam)",
              padding: "6px 10px",
              opacity: saveBusy ? 0.6 : 1,
              cursor: saveBusy ? "not-allowed" : "pointer",
            }}
          >
            [SAVE]
          </button>
          <button
            onClick={async () => {
              if (typeof onRunAgent === "function") {
                const st = selectedAgent?.builderState || {};
                const testPrompt = st.prompt || automationPrompt || `[TEST] ${selectedAgent?.name || ""}`;
                setAgentFields(selectedAgentId, { state: "running" });
                const result = await onRunAgent(selectedAgentId, testPrompt);
                applyAgentRuntimeFromBackend(result?.agent);
                if (result?.success === false) {
                  setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
                  appendAgentConsole(selectedAgentId, "ERROR", String(result.error || "Agent run failed"));
                  setToastStatus("Run failed");
                } else {
                  const rid = String(result?.run_id || "").trim();
                  setAgentFields(selectedAgentId, { state: "running", activeRunId: rid || "" });
                  if (rid) {
                    appendAgentConsole(selectedAgentId, "INFO", `Run started (${rid})`);
                  }
                  setToastStatus("Run started");
                }
                window.setTimeout(() => setToastStatus(""), 1500);
              }
            }}
            title="Run a quick test with the current prompt"
            style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
          >
            [TEST]
          </button>
          <button
            onClick={async () => {
              if (typeof onRunAgent === "function") {
                const st = selectedAgent?.builderState || {};
                const promptText = st.prompt || automationPrompt || "";
                setAgentFields(selectedAgentId, { state: "running" });
                const result = await onRunAgent(selectedAgentId, promptText);
                applyAgentRuntimeFromBackend(result?.agent);
                if (result?.success === false) {
                  setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
                  appendAgentConsole(selectedAgentId, "ERROR", String(result.error || "Agent run failed"));
                  setToastStatus("Run failed");
                } else {
                  const rid = String(result?.run_id || "").trim();
                  setAgentFields(selectedAgentId, { state: "running", activeRunId: rid || "" });
                  if (rid) {
                    appendAgentConsole(selectedAgentId, "INFO", `Run started (${rid})`);
                  }
                  setToastStatus("Run started");
                }
                window.setTimeout(() => setToastStatus(""), 1500);
              }
            }}
            title="Quick run without planner settings"
            style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
          >
            [QUICK RUN]
          </button>
          {String(selectedAgent?.activeRunId || "").trim() && typeof onCancelAgentRun === "function" ? (
            <button
              onClick={async () => {
                const rid = String(selectedAgent?.activeRunId || "").trim();
                if (!rid) return;
                try {
                  await onCancelAgentRun(rid);
                  appendAgentConsole(selectedAgentId, "INFO", `Cancel requested (${rid})`);
                  setToastStatus("Cancel requested");
                  window.setTimeout(() => setToastStatus(""), 1500);
                } catch (error) {
                  appendAgentConsole(selectedAgentId, "ERROR", `Cancel failed: ${String(error?.message || error)}`);
                  setToastStatus("Cancel failed");
                  window.setTimeout(() => setToastStatus(""), 1500);
                }
              }}
              title="Request cancellation for the active run"
              style={{ border: "1px solid var(--seam)", padding: "6px 10px", color: "var(--red-err)" }}
            >
              [CANCEL RUN]
            </button>
          ) : null}
          <button
            onClick={async () => {
              const st = selectedAgent?.builderState || {};
              setAutomationPrompt(st.prompt || "");
              if (typeof onRunAutomationFromPromptWithAgent === "function") {
                setAgentFields(selectedAgentId, { state: "running" });
                const result = await onRunAutomationFromPromptWithAgent(selectedAgent);
                setAgentFields(selectedAgentId, { state: result?.success === false ? "error" : "idle" });
                setToastStatus(result?.success === false ? "Agent run failed" : "Agent run completed");
                window.setTimeout(() => setToastStatus(""), 1500);
              }
            }}
            title="Agent run (uses planner settings)"
            style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
          >
            [AGENT RUN]
          </button>
          <button
            onClick={async () => {
              const ok = window.confirm("Delete this agent?");
              if (!ok) return;
              try {
                if (typeof onDeleteAgent === "function") {
                  await onDeleteAgent(selectedAgentId);
                }
              } finally {
                setAgents((prev) => {
                  const next = prev.filter((a) => a.id !== selectedAgentId);
                  const nextSelected = next[0]?.id || "AutomationAgent";
                  setSelectedAgentId(nextSelected);
                  return next;
                });
              }
            }}
            title="Delete this agent"
            style={{ border: "1px solid var(--seam)", padding: "6px 10px", color: "var(--red-err)" }}
          >
            [DELETE]
          </button>
          <button
            onClick={() => cloneAgent(selectedAgentId)}
            title="Clone this agent"
            style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
          >
            [CLONE]
          </button>
        </div>
      </div>

      <div className="domain-content" style={{ display: "flex", flex: 1, overflow: "hidden" }}>
        <div className="agents-list" style={{ width: "280px", borderRight: "1px solid var(--seam)", overflowY: "auto" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "10px 12px" }}>
            <div style={{ fontSize: "12px", color: "var(--dim)" }}>Agents</div>
            <button onClick={addAgent} style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}>
              [ADD]
            </button>
          </div>
          <div style={{ padding: "0 12px 8px 12px" }}>
            <input
              value={agentFilter}
              onChange={(e) => setAgentFilter(e.target.value)}
              placeholder="[Search agents]"
              style={{ width: "100%", border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
            />
          </div>
          {agents
            .filter((agent) => {
              const q = agentFilter.trim().toLowerCase();
              if (!q) return true;
              return String(agent.name || "").toLowerCase().includes(q) || String(agent.id || "").toLowerCase().includes(q);
            })
            .map((agent) => {
            const selected = agent.id === selectedAgentId;
            const glyph = agent.id === "AutomationAgent" ? "◆" : "◈";
            const last = Array.isArray(agent.console) && agent.console.length > 0 ? agent.console[agent.console.length - 1] : null;
            const statusColor =
              agent.state === "running"
                ? "var(--amber)"
                : agent.state === "error" || (last && last.level === "ERROR")
                ? "var(--red-err)"
                : "var(--green-ok)";
            return (
              <>
                <div
                  key={agent.id}
                  onClick={() => selectAgent(agent.id)}
                  draggable
                  onDragStart={(e) => {
                    e.dataTransfer.effectAllowed = "move";
                    e.dataTransfer.setData("text/plain", agent.id);
                    setDraggingAgentId(agent.id);
                  }}
                  onDragOver={(e) => {
                    e.preventDefault();
                    if (dragOverAgentId !== agent.id) setDragOverAgentId(agent.id);
                  }}
                  onDragLeave={() => {
                    if (dragOverAgentId === agent.id) setDragOverAgentId("");
                  }}
                  onDrop={(e) => {
                    e.preventDefault();
                    const fromId = e.dataTransfer.getData("text/plain");
                    setDraggingAgentId("");
                    setDragOverAgentId("");
                    reorderAgents(fromId, agent.id);
                  }}
                  onDragEnd={() => {
                    setDraggingAgentId("");
                    setDragOverAgentId("");
                  }}
                  className={[
                    "agent-row",
                    selected ? "selected" : "",
                    draggingAgentId === agent.id ? "dragging" : "",
                    dragOverAgentId === agent.id ? "drag-over" : "",
                  ].filter(Boolean).join(" ")}
                  style={{
                    padding: "10px 12px",
                    borderTop: "1px solid var(--seam)",
                    cursor: "pointer",
                    display: "flex",
                    alignItems: "center",
                    gap: "10px",
                    backgroundColor: selected ? "var(--graphite)" : "transparent",
                    color: selected ? "var(--amber)" : "var(--body)",
                    opacity: draggingAgentId === agent.id ? 0.55 : 1,
                    outline: dragOverAgentId === agent.id ? "1px dashed var(--amber)" : "none",
                    outlineOffset: "-1px",
                  }}
                >
                  <span style={{ color: "var(--dim)" }}>{glyph}</span>
                  <span
                    title={agent.state || "idle"}
                    className={["agent-status-dot", agent.state === "running" ? "running" : ""].filter(Boolean).join(" ")}
                    style={{ width: "8px", height: "8px", borderRadius: "50%", backgroundColor: statusColor, display: "inline-block" }}
                  />
                  {Array.isArray(agent.tools) && agent.tools.map(normalizeTool).includes("n8n") ? (
                    <span
                      title={String(agent?.builderState?.n8n_workflow || "").trim() ? "n8n configured" : "n8n not configured"}
                      style={{
                        width: "8px",
                        height: "8px",
                        borderRadius: "50%",
                        backgroundColor: String(agent?.builderState?.n8n_workflow || "").trim() ? "var(--green-ok)" : "var(--red-err)",
                        display: "inline-block",
                        outline: "1px solid var(--seam)",
                      }}
                    />
                  ) : null}
                  <input
                    value={agent.name}
                    onChange={(e) => renameAgent(agent.id, e.target.value)}
                    onClick={(e) => e.stopPropagation()}
                    style={{
                      flex: 1,
                      border: "1px solid var(--seam)",
                      padding: "2px 4px",
                      background: "transparent",
                      color: "var(--bright)",
                      fontFamily: "var(--font-mono)",
                      fontSize: "12px",
                    }}
                  />
                  <div style={{ display: "flex", gap: "6px" }}>
                    <button
                      onClick={async (e) => {
                        e.stopPropagation();
                        if (typeof onRunAgent === "function") {
                          const stp = agent?.builderState || {};
                          const promptText = stp.prompt || "";
                          setAgentFields(agent.id, { state: "running" });
                          const result = await onRunAgent(agent.id, promptText);
                          applyAgentRuntimeFromBackend(result?.agent);
                          if (result?.success === false) {
                            setAgentFields(agent.id, { state: "error", activeRunId: "" });
                          } else {
                            const rid = String(result?.run_id || "").trim();
                            setAgentFields(agent.id, { state: "running", activeRunId: rid || "" });
                            if (rid) {
                              appendAgentConsole(agent.id, "INFO", `Run started (${rid})`);
                            }
                          }
                        }
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}
                      title="Run"
                    >
                      ▶
                    </button>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedAgentId(agent.id);
                        cloneAgent(agent.id);
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}
                      title="Clone"
                    >
                      ⧉
                    </button>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        moveAgent(agent.id, "up");
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}
                      title="Move up"
                    >
                      ↑
                    </button>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        moveAgent(agent.id, "down");
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}
                      title="Move down"
                    >
                      ↓
                    </button>
                    <button
                      onClick={async (e) => {
                        e.stopPropagation();
                        const ok = window.confirm("Delete this agent?");
                        if (!ok) return;
                        try {
                          if (typeof onDeleteAgent === "function") {
                            await onDeleteAgent(agent.id);
                          }
                        } finally {
                          setAgents((prev) => {
                            const next = prev.filter((a) => a.id !== agent.id);
                            const nextSelected = next[0]?.id || "AutomationAgent";
                            setSelectedAgentId(nextSelected);
                            return next;
                          });
                        }
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px", color: "var(--red-err)" }}
                      title="Delete"
                    >
                      ✖
                    </button>
                  </div>
                </div>
              </>
            );
          })}
        </div>

        {mode === "configure" ? (
          <div style={{ flex: 1, padding: "20px", overflowY: "auto" }}>
            {(() => {
              const key = String(((selectedAgent.builderState || {}).helpModalKey || "")).trim();
              const entry = key ? helpContents[key] : null;
              if (!entry) return null;
              return (
                <div
                  style={{
                    position: "fixed",
                    top: 0,
                    left: 0,
                    right: 0,
                    bottom: 0,
                    backgroundColor: "rgba(0,0,0,0.5)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    zIndex: 9999,
                  }}
                >
                  <div style={{ backgroundColor: "var(--graphite)", border: "1px solid var(--seam)", width: "520px", maxWidth: "90%", padding: "14px" }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" }}>
                      <div style={{ fontSize: "14px", color: "var(--amber)" }}>{entry.title}</div>
                      <button onClick={closeHelp} style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}>[CLOSE]</button>
                    </div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--body)", whiteSpace: "pre-wrap" }}>{entry.text}</div>
                  </div>
                </div>
              );
            })()}
            <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Overview</div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: "12px", marginBottom: "18px" }}>
              <div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)" }}>Agent name</div>
                  <button onClick={() => openHelp("agent_name")} style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px" }}>[?]</button>
                </div>
                <input
                  value={selectedAgent.name || ""}
                  onChange={(e) => setAgentFields(selectedAgentId, { name: e.target.value })}
                  style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                />
              </div>
              <div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)" }}>Goal</div>
                  <button onClick={() => openHelp("goal")} style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px" }}>[?]</button>
                </div>
                <input
                  value={selectedAgent.goal || ""}
                  onChange={(e) => setAgentFields(selectedAgentId, { goal: e.target.value })}
                  style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                />
              </div>
              <div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)" }}>Strategy</div>
                  <button onClick={() => openHelp("strategy")} style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px" }}>[?]</button>
                </div>
                <input
                  value={selectedAgent.strategy || ""}
                  onChange={(e) => setAgentFields(selectedAgentId, { strategy: e.target.value })}
                  style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                />
              </div>
            </div>

            <div style={{ marginBottom: "18px", border: "1px solid var(--amber)", padding: "12px", borderRadius: "4px", backgroundColor: "rgba(200, 235, 255, 0.05)" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "8px" }}>
                <div style={{ fontSize: "13px", color: "var(--amber)", fontWeight: "bold" }}>🧠 SMART BUILDER</div>
                <div style={{ fontSize: "11px", color: "var(--dim)" }}>AI-Assisted Workflow</div>
              </div>
              <div style={{ display: "flex", gap: "10px" }}>
                <input
                  value={smartBuildGoal}
                  onChange={(e) => setSmartBuildGoal(e.target.value)}
                  placeholder="e.g., 'Research Rome history -> write report -> summarize'"
                  style={{ flex: 1, border: "1px solid var(--seam)", padding: "8px 10px", background: "var(--coal)", color: "var(--bright)", fontFamily: "var(--font-mono)", fontSize: "13px" }}
                />
                <button
                  onClick={handleSmartBuild}
                  disabled={smartBuildBusy}
                  style={{
                    border: "1px solid var(--amber)",
                    padding: "8px 16px",
                    backgroundColor: "transparent",
                    color: "var(--amber)",
                    fontSize: "12px",
                    cursor: smartBuildBusy ? "not-allowed" : "pointer",
                    whiteSpace: "nowrap",
                  }}
                >
                  {smartBuildBusy ? "✨ BUILDING..." : "✨ SMART BUILD"}
                </button>
              </div>
              {smartBuildStatus && (
                <div style={{ marginTop: "6px", fontSize: "11px", color: "var(--bright)" }}>{smartBuildStatus}</div>
              )}
            </div>
            <div
              style={{
                display: ((selectedAgent?.builderState || {}).uiCompactOverviewMode ? "none" : "grid"),
                gridTemplateColumns: "1.2fr 0.8fr",
                gap: "20px",
              }}
            >
              <div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)" }}>Behavior</div>
                  <button
                    onClick={() => {
                      const open = !!(((selectedAgent.builderState || {}).uiPanels || {}).behavior ?? true);
                      setPanelOpen(selectedAgentId, "behavior", !open);
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}
                  >
                    {(((selectedAgent.builderState || {}).uiPanels || {}).behavior ?? true) ? "[Collapse]" : "[Expand]"}
                  </button>
                </div>
                <div style={{ border: "1px solid var(--seam)", backgroundColor: "var(--coal)", padding: "10px" }}>
                  <div style={{ display: "flex", gap: "8px", marginBottom: "8px" }}>
                    <select
                      onChange={(e) => {
                        const id = e.target.value;
                        const tpl = (selectedAgent.skills || []).find((s) => s.id === id);
                        if (tpl && tpl.action?.kind === "automation_prompt") {
                          const text = tpl.action?.prompt || "";
                          setBuilderState(selectedAgentId, { prompt: text });
                          setAutomationPrompt(text);
                        }
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    >
                      <option value="">Templates</option>
                      {(selectedAgent.skills || [])
                        .filter((s) => s.action?.kind === "automation_prompt")
                        .map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                    </select>
                    <button onClick={() => openHelp("templates")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                    <input
                      placeholder="[Filter console text]"
                      onChange={(e) => setBuilderState(selectedAgentId, { consoleFilterText: e.target.value })}
                      style={{ flex: 1, border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                    <button onClick={() => openHelp("console_filter_text")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                    <select
                      onChange={(e) => setBuilderState(selectedAgentId, { consoleFilterLevel: e.target.value })}
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    >
                      <option value="">All</option>
                      <option value="SUCCESS">Success</option>
                      <option value="ERROR">Error</option>
                      <option value="INFO">Info</option>
                    </select>
                    <button onClick={() => openHelp("console_filter_level")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                  <input
                    value={(selectedAgent.builderState || {}).prompt || ""}
                    onChange={(e) => {
                      setBuilderState(selectedAgentId, { prompt: e.target.value });
                      setAutomationPrompt(e.target.value);
                    }}
                    placeholder="[Describe the automation]"
                    style={{ border: "1px solid var(--seam)", padding: "8px 10px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                  />
                  <button onClick={() => openHelp("prompt")} style={{ border: "1px solid var(--seam)", padding: "6px 8px", fontSize: "11px" }}>[?]</button>
                  </div>
                  <div style={{ display: "flex", gap: "10px", marginTop: "10px" }}>
                    <button
                      onClick={async () => {
                        setAutomationPrompt((selectedAgent.builderState || {}).prompt || "");
                        await captureConsoleForAgent(selectedAgentId, "Generate", async () => onGenerateAutomationCommand());
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "8px 12px" }}
                    >
                      [GENERATE]
                    </button>
                    <button
                      onClick={async () => {
                        setAutomationPrompt((selectedAgent.builderState || {}).prompt || "");
                        await captureConsoleForAgent(
                          selectedAgentId,
                          "Agent Run",
                          async () =>
                            typeof onRunAutomationFromPromptWithAgent === "function"
                              ? onRunAutomationFromPromptWithAgent(selectedAgent)
                              : onRunAutomationFromPrompt()
                        );
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "8px 12px" }}
                    >
                      [RUN]
                    </button>
                  </div>
                  <div style={{ fontSize: "12px", color: "var(--amber)", marginTop: "8px" }}>{automationGenerateStatus}</div>
                </div>
                <div style={{ marginTop: "12px", border: "1px solid var(--seam)", padding: "10px" }}>
                      <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "8px" }}>Permission Profile</div>
                      <div style={{ display: "flex", gap: "10px" }}>
                        <select
                          value={(() => {
                            const p = selectedAgent.permissions || [];
                            if (p.includes("terminal") && p.includes("files")) return "full";
                            if (p.includes("files")) return "dev";
                            return "safe";
                          })()}
                          onChange={(e) => {
                            const val = e.target.value;
                            let next = ["browser"];
                            if (val === "dev") next = ["browser", "files"];
                            if (val === "full") next = ["browser", "files", "terminal"];
                            setAgentFields(selectedAgentId, { permissions: next });
                          }}
                          style={{ border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", flex: 1 }}
                        >
                          <option value="safe">Safe Mode (Browser only)</option>
                          <option value="dev">Dev Mode (+ Files)</option>
                          <option value="full">Full Access (+ Terminal)</option>
                        </select>
                      </div>
                      <div style={{ marginTop: "6px", fontSize: "11px", color: "var(--dim)" }}>
                        {(() => {
                          const p = selectedAgent.permissions || [];
                          if (p.includes("terminal")) return "⚠️ Warning: Terminal access can modify your system!";
                          if (p.includes("files")) return "ℹ️ Agent can read/write local files.";
                          return "✅ Agent is restricted to the browser.";
                        })()}
                      </div>
                    </div>

                    <div style={{ marginTop: "12px", border: "1px solid var(--seam)", padding: "10px" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "10px" }}>Planner settings</div>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px" }}>
                    <div>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "6px" }}>
                        <div style={{ fontSize: "12px", color: "var(--body)" }}>Planning Mode</div>
                        <button onClick={() => openHelp("planning_mode")} style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px" }}>[?]</button>
                      </div>
                      <select
                        value={selectedAgent.taskAgentConfig?.planningMode || "AUTOMATION"}
                        onChange={(e) => setAgentConfig(selectedAgentId, { planningMode: e.target.value })}
                        style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                      >
                        <option value="AUTOMATION">AUTOMATION</option>
                        <option value="ASSISTANT">ASSISTANT</option>
                        <option value="LOCAL_ONLY">LOCAL_ONLY</option>
                      </select>
                    </div>
                    <div>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "6px" }}>
                        <div style={{ fontSize: "12px", color: "var(--body)" }}>Cloud Planning</div>
                        <button onClick={() => openHelp("use_cloud")} style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px" }}>[?]</button>
                      </div>
                      <select
                        value={selectedAgent.taskAgentConfig?.useCloud ? "true" : "false"}
                        onChange={(e) => setAgentConfig(selectedAgentId, { useCloud: e.target.value === "true" })}
                        style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                      >
                        <option value="true">Enabled</option>
                        <option value="false">Disabled</option>
                      </select>
                    </div>
                  </div>
                  <div style={{ marginTop: "10px" }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "6px" }}>
                      <div style={{ fontSize: "12px", color: "var(--body)" }}>Cloud Preference</div>
                      <button onClick={() => openHelp("cloud_preference")} style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px" }}>[?]</button>
                    </div>
                    <select
                      value={selectedAgent.taskAgentConfig?.cloudPreference || "prefer"}
                      onChange={(e) => setAgentConfig(selectedAgentId, { cloudPreference: e.target.value })}
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    >
                      <option value="prefer">Prefer Cloud</option>
                      <option value="balanced">Balanced</option>
                      <option value="avoid">Avoid Cloud</option>
                    </select>
                  </div>
                </div>
                <div style={{ border: "1px solid var(--seam)", backgroundColor: "var(--coal)", padding: "10px" }}>
                  {Array.isArray(selectedAgent.skills) && selectedAgent.skills.length > 0 ? (
                    selectedAgent.skills.map((skill) => (
                      <div key={skill.id} style={{ borderTop: "1px solid var(--seam)", padding: "10px 0" }}>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "10px" }}>
                          <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--bright)" }}>
                            {skill.name}
                            <span style={{ color: "var(--dim)", marginLeft: "10px", fontSize: "11px" }}>
                              [{skill.tool || "tool"}]{skill.safe_mode ? " [safe]" : ""}
                            </span>
                          </div>
                          <div style={{ display: "flex", gap: "8px" }}>
                            {(skill.action?.kind === "automation_prompt" || skill.action?.kind === "custom_command") && (
                              <button
                                onClick={() => loadSkillIntoBuilder(selectedAgentId, skill)}
                                style={{ border: "1px solid var(--seam)", padding: "6px 10px", fontSize: "11px" }}
                              >
                                [LOAD]
                              </button>
                            )}
                            <button
                              onClick={() => runSkill(selectedAgentId, skill)}
                              style={{ border: "1px solid var(--seam)", padding: "6px 10px", fontSize: "11px" }}
                            >
                              [RUN]
                            </button>
                          </div>
                        </div>
                      </div>
                    ))
                  ) : (
                    <div style={{ color: "var(--dim)", fontSize: "12px" }}>-- No skills --</div>
                  )}
                </div>

                <div style={{ marginTop: "12px", border: "1px solid var(--seam)", padding: "10px" }}>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 140px", gap: "10px" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                      <input
                        value={newSkillName}
                        onChange={(e) => setNewSkillName(e.target.value)}
                        placeholder="[New skill name]"
                        style={{
                          border: "1px solid var(--seam)",
                          padding: "8px 10px",
                          width: "100%",
                          background: "transparent",
                          color: "var(--bright)",
                          fontFamily: "var(--font-mono)",
                        }}
                      />
                      <button onClick={() => openHelp("skills_new_name")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                      <select
                        value={newSkillKind}
                        onChange={(e) => setNewSkillKind(e.target.value)}
                        style={{
                          border: "1px solid var(--seam)",
                          padding: "8px 10px",
                          width: "100%",
                          background: "transparent",
                          color: "var(--bright)",
                          fontFamily: "var(--font-mono)",
                        }}
                      >
                        <option value="automation_prompt">Prompt Skill</option>
                        <option value="custom_command">JSON Skill</option>
                      </select>
                      <button onClick={() => openHelp("skills_kind")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                    </div>
                  </div>
                  <div style={{ marginTop: "10px" }}>
                    <textarea
                      value={newSkillPayload}
                      onChange={(e) => setNewSkillPayload(e.target.value)}
                      placeholder={newSkillKind === "custom_command" ? '[JSON command payload]' : "[Prompt template]"}
                      rows={4}
                      style={{
                        border: "1px solid var(--seam)",
                        padding: "10px",
                        width: "100%",
                        background: "transparent",
                        color: "var(--bright)",
                        fontFamily: "var(--font-mono)",
                        resize: "vertical",
                      }}
                    />
                    <div style={{ marginTop: "6px" }}>
                      <button onClick={() => openHelp("skills_payload")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                    </div>
                  </div>
                  <div style={{ marginTop: "10px", display: "flex", gap: "10px" }}>
                    <button onClick={() => addSkillToAgent(selectedAgentId)} style={{ border: "1px solid var(--seam)", padding: "8px 12px" }}>
                      [ADD SKILL]
                    </button>
                  </div>
                </div>

                <div style={{ marginTop: "20px" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "10px" }}>Activity</div>
                  <div style={{ backgroundColor: "var(--coal)", padding: "10px", fontFamily: "var(--font-mono)", fontSize: "12px", maxHeight: "220px", overflow: "auto" }}>
                    {collapsedAgentConsole.length > 0 ? (
                      collapsedAgentConsole.map((line, i) => (
                        <div key={i} style={{ color: line.level === "ERROR" ? "var(--red-err)" : line.level === "SUCCESS" ? "var(--green-ok)" : "var(--body)" }}>
                          [{line.timestamp}] {line.level} {line.message} {line.count > 1 ? `×${line.count}` : ""}
                        </div>
                      ))
                    ) : (
                      <div style={{ color: "var(--dim)" }}>-- No agent entries --</div>
                    )}
                  </div>
                  <div style={{ marginTop: "10px", border: "1px solid var(--seam)", padding: "10px" }}>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Execution timeline (last run)</div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--body)" }}>
                      {(() => {
                        const planEntry = (selectedAgent.console || []).slice().reverse().find((l) => l.event_type === "PLAN_CREATED");
                        const steps = (planEntry && planEntry.metadata && Array.isArray(planEntry.metadata.steps)) ? planEntry.metadata.steps : [];
                        if (!steps || steps.length === 0) return <div style={{ color: "var(--dim)" }}>-- No plan --</div>;
                        return steps.map((s, i) => {
                          const ok = !!s.success;
                          const label = `${String(s.action || "unknown")}`;
                          const info = `${ok ? "✓" : "✗"} ${label} • ${Number(s.duration_ms || 0).toFixed(0)}ms`;
                          return <div key={i} style={{ color: ok ? "var(--green-ok)" : "var(--red-err)" }}>{info}</div>;
                        });
                      })()}
                    </div>
                  </div>
                  <div style={{ marginTop: "10px", border: "1px solid var(--amber)", padding: "12px", borderRadius: "4px" }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "8px" }}>
                      <div style={{ fontSize: "12px", color: "var(--amber)", fontWeight: "bold" }}>🧠 AGENT MEMORY</div>
                      <button 
                        onClick={() => refreshAssistantMemory && refreshAssistantMemory()} 
                        style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "10px" }}
                      >
                        [REFRESH]
                      </button>
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px" }}>
                      <div>
                        <div style={{ fontSize: "11px", color: "var(--dim)", marginBottom: "4px" }}>Short-term (Last runs)</div>
                        <div style={{ backgroundColor: "var(--coal)", padding: "6px", fontFamily: "var(--font-mono)", fontSize: "11px", color: "var(--body)", maxHeight: "150px", overflowY: "auto", border: "1px solid var(--seam)" }}>
                          {Array.isArray(selectedAgent.short_term_memory) && selectedAgent.short_term_memory.length > 0 ? (
                            selectedAgent.short_term_memory.slice().reverse().map((m, i) => (
                              <div key={i} style={{ borderBottom: "1px solid var(--seam)", padding: "4px 0", marginBottom: "4px" }}>
                                <div style={{ color: "var(--amber)" }}>{m.goal}</div>
                                <div style={{ color: "var(--bright)", margin: "2px 0" }}>{m.summary}</div>
                                <div style={{ color: "var(--dim)", fontSize: "10px" }}>{m.time} • {m.success ? "SUCCESS" : "FAILED"}</div>
                                {m.metrics && (
                                  <div style={{ display: "flex", gap: "8px", marginTop: "4px", fontSize: "9px", color: "var(--amber)" }}>
                                    <span>Q: {m.metrics.quality_score?.toFixed(2)}</span>
                                    <span>C: {m.metrics.coherence?.toFixed(2)}</span>
                                    <span>Comp: {m.metrics.completeness?.toFixed(2)}</span>
                                  </div>
                                )}
                              </div>
                            ))
                          ) : (
                            <div style={{ color: "var(--dim)" }}>-- No recent runs --</div>
                          )}
                        </div>
                      </div>
                      <div>
                        <div style={{ fontSize: "11px", color: "var(--dim)", marginBottom: "4px" }}>Learned Procedures</div>
                        <div style={{ backgroundColor: "var(--coal)", padding: "6px", fontFamily: "var(--font-mono)", fontSize: "11px", color: "var(--body)", maxHeight: "150px", overflowY: "auto", border: "1px solid var(--seam)" }}>
                          {Array.isArray(selectedAgent.procedures) && selectedAgent.procedures.length > 0 ? (
                            selectedAgent.procedures.map((p, i) => (
                              <div key={i} style={{ borderBottom: "1px solid var(--seam)", padding: "4px 0", marginBottom: "4px" }}>
                                <div style={{ color: "var(--amber)" }}>{p.name || "Unnamed Procedure"}</div>
                                <div style={{ color: "var(--bright)", fontSize: "10px" }}>{p.description}</div>
                              </div>
                            ))
                          ) : (
                            <div style={{ color: "var(--dim)" }}>-- No procedures learned yet --</div>
                          )}
                        </div>
                      </div>
                    </div>
                    <div style={{ marginTop: "10px" }}>
                      <div style={{ fontSize: "11px", color: "var(--dim)", marginBottom: "4px" }}>Long-term (Insights & Facts)</div>
                      <div style={{ backgroundColor: "var(--coal)", padding: "6px", fontFamily: "var(--font-mono)", fontSize: "11px", color: "var(--body)", maxHeight: "100px", overflowY: "auto", border: "1px solid var(--seam)" }}>
                        {Array.isArray(selectedAgent.long_term_memory) && selectedAgent.long_term_memory.length > 0 ? (
                          selectedAgent.long_term_memory.map((m, i) => (
                            <div key={i} style={{ borderBottom: "1px solid var(--seam)", padding: "2px 0" }}>
                              • {m.summary || m.text || JSON.stringify(m)}
                            </div>
                          ))
                        ) : (
                          <div style={{ color: "var(--dim)" }}>-- No long-term memory --</div>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)" }}>Capabilities</div>
                  <button
                    onClick={() => {
                      const open = !!(((selectedAgent.builderState || {}).uiPanels || {}).capabilities ?? true);
                      setPanelOpen(selectedAgentId, "capabilities", !open);
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}
                  >
                    {(((selectedAgent.builderState || {}).uiPanels || {}).capabilities ?? true) ? "[Collapse]" : "[Expand]"}
                  </button>
                </div>
                {(((selectedAgent.builderState || {}).uiPanels || {}).capabilities ?? true) && (
                  <div>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "10px" }}>Planner & Router Settings</div>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px" }}>
                      <div>
                        <div style={{ fontSize: "12px", color: "var(--body)", marginBottom: "6px" }}>Planning Mode</div>
                        <select
                          value={selectedAgent.taskAgentConfig?.planningMode || "AUTOMATION"}
                          onChange={(e) => setAgentConfig(selectedAgentId, { planningMode: e.target.value })}
                          style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                        >
                          <option value="AUTOMATION">AUTOMATION</option>
                          <option value="ASSISTANT">ASSISTANT</option>
                          <option value="LOCAL_ONLY">LOCAL_ONLY</option>
                        </select>
                      </div>
                      <div>
                        <div style={{ fontSize: "12px", color: "var(--body)", marginBottom: "6px" }}>Cloud Planning</div>
                        <select
                          value={selectedAgent.taskAgentConfig?.useCloud ? "true" : "false"}
                          onChange={(e) => setAgentConfig(selectedAgentId, { useCloud: e.target.value === "true" })}
                          style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                        >
                          <option value="true">Enabled</option>
                          <option value="false">Disabled</option>
                        </select>
                      </div>
                    </div>
                    <div style={{ marginTop: "10px" }}>
                      <div style={{ fontSize: "12px", color: "var(--body)", marginBottom: "6px" }}>Cloud Preference</div>
                      <select
                        value={selectedAgent.taskAgentConfig?.cloudPreference || "prefer"}
                        onChange={(e) => setAgentConfig(selectedAgentId, { cloudPreference: e.target.value })}
                        style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                      >
                        <option value="prefer">Prefer Cloud</option>
                        <option value="balanced">Balanced</option>
                        <option value="avoid">Avoid Cloud</option>
                      </select>
                    </div>
                  </div>
                )}

                <div style={{ marginTop: "14px", border: "1px solid var(--seam)", padding: "10px" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "10px" }}>Policies</div>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
                    <div>
                      <div style={{ fontSize: "12px", color: "var(--body)", marginBottom: "6px" }}>approval_mode</div>
                      <select
                        value={selectedAgent.policies?.approval_mode || "allow"}
                        onChange={(e) => setAgentPolicies(selectedAgentId, { approval_mode: e.target.value })}
                        style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                      >
                        <option value="allow">allow</option>
                        <option value="permissive">permissive</option>
                        <option value="review">review</option>
                      </select>
                    </div>
                    <div>
                      <div style={{ fontSize: "12px", color: "var(--body)", marginBottom: "6px" }}>risk_threshold</div>
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 60px", gap: "8px", alignItems: "center" }}>
                        <input
                          type="range"
                          min="0"
                          max="1"
                          step="0.05"
                          value={Number(selectedAgent.policies?.risk_threshold ?? 0.7)}
                          onChange={(e) => setAgentPolicies(selectedAgentId, { risk_threshold: Number(e.target.value || 0) })}
                          style={{ width: "100%" }}
                        />
                        <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--bright)" }}>
                          {Number(selectedAgent.policies?.risk_threshold ?? 0.7).toFixed(2)}
                        </div>
                      </div>
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: "8px", marginTop: "10px" }}>
                    <button
                      onClick={() => {
                        const mode = selectedAgent.policies?.approval_mode;
                        if (mode === "allow" && typeof onSetAutomationPolicyAllow === "function") {
                          onSetAutomationPolicyAllow();
                          appendAgentConsole(selectedAgentId, "INFO", "Policy applied to runtime: allow");
                          return;
                        }
                        if (mode === "permissive" && typeof onSetAutomationPolicyPermissive === "function") {
                          onSetAutomationPolicyPermissive();
                          appendAgentConsole(selectedAgentId, "INFO", "Policy applied to runtime: permissive");
                          return;
                        }
                        appendAgentConsole(selectedAgentId, "INFO", `Policy stored for agent only: ${mode}`);
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                    >
                      [APPLY POLICY]
                    </button>
                  </div>
                </div>
                <div style={{ marginTop: "14px", border: "1px solid var(--seam)", padding: "10px" }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" }}>
                    <div style={{ fontSize: "12px", color: "var(--dim)" }}>Automation</div>
                    <button
                      onClick={() => {
                        const open = !!(((selectedAgent.builderState || {}).uiPanels || {}).automation ?? true);
                        setPanelOpen(selectedAgentId, "automation", !open);
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}
                    >
                      {(((selectedAgent.builderState || {}).uiPanels || {}).automation ?? true) ? "[Collapse]" : "[Expand]"}
                    </button>
                  </div>
                  <div style={{ display: (((selectedAgent.builderState || {}).uiPanels || {}).automation ?? true) ? "block" : "none" }}>
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
                        <div data-trigger-box="cron" style={{ border: "1px solid var(--seam)", padding: "8px" }}>
                          <div style={{ fontSize: "11px", color: "var(--dim)", marginBottom: "6px" }}>Cron</div>
                          <input
                            placeholder="* * * * *"
                            defaultValue="*/5 * * * *"
                            data-role="cron-schedule"
                            onKeyDown={(e) => {
                              if (e.key !== "Enter") return;
                              const wrap = e.currentTarget.closest("[data-trigger-box='cron']");
                              const schedule = String(wrap?.querySelector("[data-role='cron-schedule']")?.value || "").trim();
                              const prompt = String(wrap?.querySelector("[data-role='cron-prompt']")?.value || "").trim();
                              const requireLast = Boolean(wrap?.querySelector("[data-role='cron-require-last']")?.checked);
                              if (!schedule) return;
                              const err = validateCron(schedule);
                              if (err) {
                                setToastStatus(err);
                                window.setTimeout(() => setToastStatus(""), 2000);
                                return;
                              }
                              addTrigger({
                                id: `cron_${Date.now().toString(16)}_${Math.random().toString(16).slice(2)}`,
                                type: "cron",
                                schedule,
                                require_last_success: requireLast,
                                prompt,
                              });
                              const scheduleInput = wrap?.querySelector("[data-role='cron-schedule']");
                              if (scheduleInput) scheduleInput.value = "";
                            }}
                            style={{ width: "100%", border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)", fontSize: "12px" }}
                          />
                          <input
                            data-role="cron-prompt"
                            placeholder="[Optional prompt override]"
                            style={{ width: "100%", border: "1px solid var(--seam)", padding: "6px 8px", marginTop: "6px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)", fontSize: "12px" }}
                          />
                          <div style={{ marginTop: "6px", display: "flex", gap: "8px", alignItems: "center" }}>
                            <button
                              onClick={(e) => {
                                const wrap = e.currentTarget.closest("[data-trigger-box='cron']");
                                const schedule = String(wrap?.querySelector("[data-role='cron-schedule']")?.value || "").trim();
                                const prompt = String(wrap?.querySelector("[data-role='cron-prompt']")?.value || "").trim();
                                const requireLast = Boolean(wrap?.querySelector("[data-role='cron-require-last']")?.checked);
                                if (!schedule) return;
                                const err = validateCron(schedule);
                                if (err) {
                                  setToastStatus(err);
                                  window.setTimeout(() => setToastStatus(""), 2000);
                                  return;
                                }
                                addTrigger({
                                  id: `cron_${Date.now().toString(16)}_${Math.random().toString(16).slice(2)}`,
                                  type: "cron",
                                  schedule,
                                  require_last_success: requireLast,
                                  prompt,
                                });
                                const scheduleInput = wrap?.querySelector("[data-role='cron-schedule']");
                                if (scheduleInput) scheduleInput.value = "";
                              }}
                              style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}
                            >
                              [ADD]
                            </button>
                            <label style={{ display: "flex", gap: "6px", alignItems: "center", fontSize: "11px", color: "var(--dim)", fontFamily: "var(--font-mono)" }}>
                              <input data-role="cron-require-last" type="checkbox" />
                              If last run succeeded
                            </label>
                            <div style={{ fontSize: "11px", color: "var(--dim)" }}>Executes agent goal/prompt on schedule</div>
                          </div>
                        </div>
    
                        <div style={{ border: "1px solid var(--seam)", padding: "8px" }}>
                          <div style={{ fontSize: "11px", color: "var(--dim)", marginBottom: "6px" }}>If last run succeeded</div>
                          <input
                            placeholder="[Prompt to run after a success]"
                            onKeyDown={(e) => {
                              if (e.key !== "Enter") return;
                              const prompt = String(e.currentTarget.value || "").trim();
                              if (!prompt) return;
                              addTrigger({ id: `on_success_${Date.now().toString(16)}_${Math.random().toString(16).slice(2)}`, type: "on_success", prompt, cooldown_sec: 60 });
                              e.currentTarget.value = "";
                            }}
                            style={{ width: "100%", border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)", fontSize: "12px" }}
                          />
                          <div style={{ marginTop: "6px", fontSize: "11px", color: "var(--dim)" }}>Cooldown defaults to 60s</div>
                        </div>
                      </div>
    
                      <div style={{ marginTop: "8px", border: "1px solid var(--seam)", padding: "8px" }}>
                        <div style={{ fontSize: "11px", color: "var(--dim)", marginBottom: "6px" }}>File created</div>
                        <div style={{ display: "flex", gap: "8px" }}>
                          <input
                            placeholder="/path/to/watch"
                            onKeyDown={(e) => {
                              if (e.key !== "Enter") return;
                              const path = String(e.currentTarget.value || "").trim();
                              if (!path) return;
                              addTrigger({ id: `file_created_${Date.now().toString(16)}_${Math.random().toString(16).slice(2)}`, type: "file_created", path });
                              e.currentTarget.value = "";
                            }}
                            style={{ flex: 1, border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)", fontSize: "12px" }}
                          />
                          <button
                            onClick={(e) => {
                              const input = e.currentTarget.previousSibling;
                              const path = String(input?.value || "").trim();
                              if (!path) return;
                              addTrigger({ id: `file_created_${Date.now().toString(16)}_${Math.random().toString(16).slice(2)}`, type: "file_created", path });
                              if (input) input.value = "";
                            }}
                            style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                          >
                            [ADD]
                          </button>
                        </div>
                      </div>
                      <div style={{ marginTop: "8px", fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--body)" }}>
                        {Array.isArray(selectedAgent.triggers) && selectedAgent.triggers.length > 0 ? (
                          selectedAgent.triggers.map((t, i) => {
                            const label =
                              typeof t === "string"
                                ? t
                                : t?.type === "file_created"
                                ? `file_created: ${String(t.path || "")}`
                                : t?.type === "cron"
                                ? `cron: ${String(t.schedule || "")}${t.require_last_success ? " (last success)" : ""}${String(t.prompt || "").trim() ? ` → ${String(t.prompt || "").trim()}` : ""}`
                                : t?.type === "on_success"
                                ? `if last run succeeded: ${String(t.prompt || "")} (cooldown ${Number(t.cooldown_sec || 60)}s)`
                                : JSON.stringify(t);
                            return (
                              <div key={i} style={{ borderTop: "1px solid var(--seam)", padding: "6px 0", display: "flex", gap: "8px", alignItems: "center" }}>
                                <div style={{ flex: 1 }}>{label}</div>
                                <button
                                  onClick={() => removeTriggerAt(i)}
                                  style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px", color: "var(--red-err)" }}
                                  title="Remove trigger"
                                >
                                  ✖
                                </button>
                              </div>
                            );
                          })
                        ) : (
                          <div style={{ color: "var(--dim)" }}>-- No triggers --</div>
                        )}
                      </div>
                    </div>
                  </div>
                <div style={{ marginTop: "14px", border: "1px solid var(--seam)", padding: "10px" }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" }}>
                    <div style={{ fontSize: "12px", color: "var(--dim)" }}>Tools & Workflows</div>
                    <button
                      onClick={() => {
                        const open = !!(((selectedAgent.builderState || {}).uiPanels || {}).tools ?? true);
                        setPanelOpen(selectedAgentId, "tools", !open);
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}
                    >
                      {(((selectedAgent.builderState || {}).uiPanels || {}).tools ?? true) ? "[Collapse]" : "[Expand]"}
                    </button>
                  </div>
                  <div style={{ display: "flex", gap: "6px", flexWrap: "wrap", marginBottom: "8px" }}>
                    <button
                      onClick={() => toggleTool("desktop")}
                      style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px", color: hasTool("desktop") ? "var(--amber)" : "var(--body)" }}
                    >
                      Desktop
                    </button>
                    <button
                      onClick={() => toggleTool("browser")}
                      style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px", color: hasTool("browser") ? "var(--amber)" : "var(--body)" }}
                    >
                      Browser
                    </button>
                    <button
                      onClick={() => toggleTool("skill")}
                      style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px", color: hasTool("skill") ? "var(--amber)" : "var(--body)" }}
                    >
                      Skills
                    </button>
                    <button
                      onClick={() => toggleTool("n8n")}
                      style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px", color: hasTool("n8n") ? "var(--amber)" : "var(--body)" }}
                    >
                      Workflows (n8n)
                    </button>
                  </div>
                  {hasTool("n8n") && (
                    <div style={{ marginBottom: "8px" }}>
                      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "6px" }}>
                        <div style={{ fontSize: "11px", color: "var(--dim)" }}>Default workflow</div>
                        <button onClick={() => openHelp("n8n_workflow")} style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px" }}>[?]</button>
                      </div>
                      <input
                        value={selectedAgent?.builderState?.n8n_workflow || ""}
                        onChange={(e) => setBuilderState(selectedAgentId, { n8n_workflow: e.target.value })}
                        placeholder="send_email_report"
                        style={{ width: "100%", border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)", fontSize: "12px" }}
                      />
                      {!String(selectedAgent?.builderState?.n8n_workflow || "").trim() && (
                        <div style={{ marginTop: "6px", fontSize: "11px", color: "var(--red-err)" }}>workflow not found: no workflow name set</div>
                      )}
                      <div style={{ marginTop: "10px", display: "flex", gap: "8px" }}>
                        <button
                          onClick={async () => {
                            const wf = String((selectedAgent?.builderState || {}).n8n_workflow || "").trim();
                            if (!wf) {
                              appendAgentConsole(selectedAgentId, "ERROR", "Set a default workflow before testing");
                              setToastStatus("Workflow required");
                              window.setTimeout(() => setToastStatus(""), 1200);
                              return;
                            }
                            if (!hasTool("n8n")) {
                              appendAgentConsole(selectedAgentId, "ERROR", "Add 'n8n' to tools before testing");
                              setToastStatus("Add n8n tool");
                              window.setTimeout(() => setToastStatus(""), 1200);
                              return;
                            }
                            try {
                              setAgentFields(selectedAgentId, { state: "running" });
                              const plan = [
                                { action: "n8n.run_workflow", workflow: wf, input: { source: "agents_ui_test" } },
                              ];
                              const result = await onRunAgent(selectedAgentId, `Run workflow ${wf}`, undefined, plan);
                              applyAgentRuntimeFromBackend(result?.agent);
                              if (result?.success === false) {
                                setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
                                appendAgentConsole(selectedAgentId, "ERROR", String(result?.error || "n8n run failed"));
                                setToastStatus("n8n failed");
                              } else {
                                const rid = String(result?.run_id || "").trim();
                                setAgentFields(selectedAgentId, { state: "running", activeRunId: rid || "" });
                                appendAgentConsole(selectedAgentId, "INFO", `Workflow started${rid ? ` (${rid})` : ""}`);
                                setToastStatus("n8n started");
                              }
                              window.setTimeout(() => setToastStatus(""), 1200);
                            } catch (error) {
                              setAgentFields(selectedAgentId, { state: "error" });
                              appendAgentConsole(selectedAgentId, "ERROR", `n8n test error: ${error.message}`);
                              setToastStatus("n8n test error");
                              window.setTimeout(() => setToastStatus(""), 1500);
                            }
                          }}
                          style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                        >
                          [TEST WORKFLOW]
                        </button>
                        <div style={{ fontSize: "11px", color: "var(--dim)", alignSelf: "center" }}>
                          Uses http://localhost:5678 by default if not configured
                        </div>
                      </div>
                    </div>
                  )}
                  <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                    <input
                      placeholder="[Add tool]"
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          addAgentItem(selectedAgentId, "tools", e.currentTarget.value);
                          e.currentTarget.value = "";
                        }
                      }}
                      style={{ flex: 1, border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                    <button onClick={() => openHelp("capabilities_add_tool")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                    <button
                      onClick={(e) => {
                        const input = e.currentTarget.previousSibling;
                        if (input && input.value) {
                          addAgentItem(selectedAgentId, "tools", input.value);
                          input.value = "";
                        }
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                    >
                      [ADD]
                    </button>
                  </div>
                  <div style={{ marginTop: "8px", fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--body)" }}>
                    {Array.isArray(selectedAgent.tools) && selectedAgent.tools.length > 0 ? (
                      selectedAgent.tools.map((t, i) => {
                        const tool = normalizeTool(t);
                        const tag = tool === "n8n" ? "WORKFLOWS" : tool === "browser" ? "BROWSER" : tool === "desktop" ? "DESKTOP" : tool === "skill" ? "SKILL" : "TOOL";
                        const tagColor = tool === "n8n" || tool === "skill" ? "var(--amber)" : "var(--dim)";
                        return (
                          <div key={i} style={{ borderTop: "1px solid var(--seam)", padding: "6px 0", display: "flex", gap: "8px", alignItems: "center" }}>
                            <div style={{ fontSize: "10px", color: tagColor, border: "1px solid var(--seam)", padding: "1px 5px" }}>{tag}</div>
                            <div style={{ flex: 1 }}>{tool}</div>
                          </div>
                        );
                      })
                    ) : (
                      <div style={{ color: "var(--dim)" }}>-- No tools --</div>
                    )}
                  </div>
                </div>
              </div>
            </div>

            <div style={{ marginTop: "22px", display: "grid", gridTemplateColumns: "1fr 1fr", gap: "20px" }}>
              <div>
                <h3 style={{ fontSize: "14px", color: "var(--dim)", marginBottom: "10px" }}>AGENT BUILDER (PROMPT)</h3>
                  <div style={{ display: "flex", gap: "8px", marginBottom: "8px" }}>
                    <select
                      onChange={(e) => {
                        const id = e.target.value;
                        const tpl = (selectedAgent.skills || []).find((s) => s.id === id);
                        if (tpl && tpl.action?.kind === "automation_prompt") {
                          const text = tpl.action?.prompt || "";
                          setBuilderState(selectedAgentId, { prompt: text });
                          setAutomationPrompt(text);
                        }
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    >
                      <option value="">Templates</option>
                      {(selectedAgent.skills || [])
                        .filter((s) => s.action?.kind === "automation_prompt")
                        .map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                    </select>
                    <input
                      placeholder="[Filter console text]"
                      onChange={(e) => setBuilderState(selectedAgentId, { consoleFilterText: e.target.value })}
                      style={{ flex: 1, border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                    <select
                      onChange={(e) => setBuilderState(selectedAgentId, { consoleFilterLevel: e.target.value })}
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    >
                      <option value="">All</option>
                      <option value="SUCCESS">Success</option>
                      <option value="ERROR">Error</option>
                      <option value="INFO">Info</option>
                    </select>
                  </div>
                <input
                  value={st.prompt || ""}
                  onChange={(e) => {
                    setBuilderState(selectedAgentId, { prompt: e.target.value });
                    setAutomationPrompt(e.target.value);
                  }}
                  placeholder="[Describe the automation]"
                  style={{ border: "1px solid var(--seam)", padding: "8px 10px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                />
                <div style={{ display: "flex", gap: "10px", marginTop: "10px" }}>
                  <button
                    onClick={async () => {
                      setAutomationPrompt(st.prompt || "");
                      await captureConsoleForAgent(selectedAgentId, "Generate", async () => onGenerateAutomationCommand());
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "8px 12px" }}
                  >
                    [GENERATE]
                  </button>
                  <button
                    onClick={async () => {
                      setAutomationPrompt(st.prompt || "");
                      await captureConsoleForAgent(
                        selectedAgentId,
                        "Run",
                        async () =>
                          typeof onRunAutomationFromPromptWithAgent === "function"
                            ? onRunAutomationFromPromptWithAgent(selectedAgent)
                            : onRunAutomationFromPrompt()
                      );
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "8px 12px" }}
                  >
                    [RUN]
                  </button>
                </div>
                <div style={{ fontSize: "12px", color: "var(--amber)", marginTop: "8px" }}>{automationGenerateStatus}</div>
                {Array.isArray(automationClarifications) && automationClarifications.length > 0 && (
                  <div style={{ marginTop: "8px", fontSize: "12px", color: "var(--body)" }}>
                    Need details:
                    <ul style={{ margin: "6px 0 0 16px" }}>
                      {automationClarifications.map((q, i) => (
                        <li key={i}>{q}</li>
                      ))}
                    </ul>
                  </div>
                )}
                <div style={{ marginTop: "8px", fontSize: "12px", color: "var(--dim)" }}>
                  Plan target: {selectedAgent.taskAgentConfig?.useCloud ? "Cloud" : "Local"} • Mode: {selectedAgent.taskAgentConfig?.planningMode || "AUTOMATION"} • Pref:{" "}
                  {selectedAgent.taskAgentConfig?.cloudPreference || "prefer"}
                </div>
              </div>

              <div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                    <div style={{ fontSize: "14px", color: "var(--dim)" }}>CUSTOM COMMAND (JSON)</div>
                    <button onClick={() => openHelp("custom_command_json")} style={{ border: "1px solid var(--seam)", padding: "2px 6px", fontSize: "11px" }}>[?]</button>
                  </div>
                  <button
                    onClick={() => setBuilderState(selectedAgentId, { uiAdvancedCollapsed: !((selectedAgent.builderState || {}).uiAdvancedCollapsed !== false) })}
                    style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}
                  >
                    {((selectedAgent.builderState || {}).uiAdvancedCollapsed !== false) ? "[Expand]" : "[Collapse]"}
                  </button>
                </div>
                <div style={{ display: ((selectedAgent.builderState || {}).uiAdvancedCollapsed !== false) ? "none" : "block" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "8px", marginBottom: "8px" }}>
                  <input
                    value={st.customCommandName || ""}
                    onChange={(e) => {
                      setBuilderState(selectedAgentId, { customCommandName: e.target.value });
                      setAutomationCommandName(e.target.value);
                    }}
                    placeholder="[Action name]"
                    style={{ border: "1px solid var(--seam)", padding: "8px 10px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                  />
                  <button onClick={() => openHelp("custom_command_name")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                </div>
                <textarea
                  value={st.customCommandJson || ""}
                  onChange={(e) => {
                    setBuilderState(selectedAgentId, { customCommandJson: e.target.value });
                    setAutomationCommandJson(e.target.value);
                  }}
                  placeholder='{"tool": "browser", "action": "open_page", "params": {"url": "https://example.com"}}'
                  rows={8}
                  style={{ border: "1px solid var(--seam)", padding: "10px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)", resize: "vertical" }}
                />
                <div style={{ marginTop: "6px" }}>
                  <button onClick={() => openHelp("custom_command_json")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                </div>
                <div style={{ display: "flex", gap: "10px", marginTop: "10px" }}>
                  <button
                    onClick={async () => {
                      setAutomationCommandName(st.customCommandName || "");
                      setAutomationCommandJson(st.customCommandJson || "");
                      await captureConsoleForAgent(
                        selectedAgentId,
                        `Run custom: ${st.customCommandName || "action"}`,
                        async () =>
                          typeof onRunCustomAutomationWithAgent === "function"
                            ? onRunCustomAutomationWithAgent(selectedAgent)
                            : onRunCustomAutomation()
                      );
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "8px 12px" }}
                  >
                    [RUN CUSTOM]
                  </button>
                </div>
                </div>
              </div>
            </div>

            <div style={{ marginTop: "22px", borderTop: "1px solid var(--seam)", paddingTop: "18px" }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" }}>
                <div style={{ fontSize: "14px", color: "var(--dim)" }}>DIRECT TOOLS (BACKWARD COMPATIBLE)</div>
                <button
                  onClick={() => setBuilderState(selectedAgentId, { uiDirectToolsCollapsed: !((selectedAgent.builderState || {}).uiDirectToolsCollapsed !== false) })}
                  style={{ border: "1px solid var(--seam)", padding: "4px 8px", fontSize: "11px" }}
                >
                  {((selectedAgent.builderState || {}).uiDirectToolsCollapsed !== false) ? "[Expand]" : "[Collapse]"}
                </button>
              </div>
              <div style={{ display: ((selectedAgent.builderState || {}).uiDirectToolsCollapsed !== false) ? "none" : "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: "14px" }}>
                <div style={{ border: "1px solid var(--seam)", padding: "10px" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "8px" }}>Open App</div>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                    <input
                      value={appName}
                      onChange={(e) => {
                        setBuilderState(selectedAgentId, { appName: e.target.value });
                        setAppName(e.target.value);
                      }}
                      placeholder="[Application name]"
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", flex: 1, background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                    <button onClick={() => openHelp("open_app")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                  </div>
                  <button
                    onClick={async () => {
                      await captureConsoleForAgent(selectedAgentId, "Open application", async () =>
                        typeof onExecuteOpenAppWithAgent === "function" ? onExecuteOpenAppWithAgent(selectedAgent) : onExecuteOpenApp()
                      );
                    }}
                    style={{ marginTop: "10px", border: "1px solid var(--seam)", padding: "6px 10px", width: "100%" }}
                  >
                    [RUN]
                  </button>
                </div>
                <div style={{ border: "1px solid var(--seam)", padding: "10px" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "8px" }}>Open Page</div>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                    <input
                      value={pageUrl}
                      onChange={(e) => {
                        setBuilderState(selectedAgentId, { pageUrl: e.target.value });
                        setPageUrl(e.target.value);
                      }}
                      placeholder="[URL]"
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", flex: 1, background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                    <button onClick={() => openHelp("open_page_url")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                  </div>
                  <button
                    onClick={async () => {
                      await captureConsoleForAgent(selectedAgentId, "Open page", async () =>
                        typeof onExecuteOpenPageWithAgent === "function" ? onExecuteOpenPageWithAgent(selectedAgent) : onExecuteOpenPage()
                      );
                    }}
                    style={{ marginTop: "10px", border: "1px solid var(--seam)", padding: "6px 10px", width: "100%" }}
                  >
                    [RUN]
                  </button>
                </div>
                <div style={{ border: "1px solid var(--seam)", padding: "10px" }}>
                  <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "8px" }}>Search Web</div>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                    <input
                      value={searchQuery}
                      onChange={(e) => {
                        setBuilderState(selectedAgentId, { searchQuery: e.target.value });
                        setSearchQuery(e.target.value);
                      }}
                      placeholder="[Search query]"
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", flex: 1, background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                    <button onClick={() => openHelp("search_query")} style={{ border: "1px solid var(--seam)", padding: "4px 6px", fontSize: "11px" }}>[?]</button>
                  </div>
                  <button
                    onClick={async () => {
                      await captureConsoleForAgent(selectedAgentId, "Search web", async () =>
                        typeof onExecuteSearchWithAgent === "function" ? onExecuteSearchWithAgent(selectedAgent) : onExecuteSearch()
                      );
                    }}
                    style={{ marginTop: "10px", border: "1px solid var(--seam)", padding: "6px 10px", width: "100%" }}
                  >
                    [RUN]
                  </button>
                </div>
              </div>
            </div>
          </div>
        ) : mode === "use" ? (
          <div style={{ flex: 1, padding: "20px", overflowY: "auto" }}>
            <div style={{ maxWidth: "800px", margin: "0 auto" }}>
              <div style={{ textAlign: "center", marginBottom: "8px" }}>
                <h2 style={{ fontSize: "18px", color: "var(--bright)", marginBottom: "8px" }}>What would you like to do?</h2>
                <p style={{ fontSize: "14px", color: "var(--dim)" }}>Describe a task or pick a quick action</p>
              </div>
              <div style={{ fontSize: "12px", color: "var(--body)", fontFamily: "var(--font-mono)", border: "1px dashed var(--seam)", padding: "6px 10px", borderRadius: "6px", marginBottom: "20px", display: "flex", justifyContent: "space-between", gap: "12px" }}>
                <div>
                  Interval: {typeof selectedAgent.auto_run_interval_sec === "number" && selectedAgent.auto_run_interval_sec > 0 ? `${Math.round(selectedAgent.auto_run_interval_sec / 60)}m` : "-"}
                </div>
                <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, textAlign: "right" }}>
                  {lastConsole ? `Last: ${lastConsole.timestamp} • ${lastConsole.level} • ${String(lastConsole.message || "").slice(0, 120)}` : "Last: -"}
                </div>
              </div>

              <div style={{ display: "flex", gap: "12px", flexWrap: "wrap", marginBottom: "16px", justifyContent: "center" }}>
                {useSuggestions.map((s, i) => (
                  <button
                    key={i}
                    onClick={async () => {
                      setBuilderState(selectedAgentId, { prompt: s });
                      await showApprovalModal(s);
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "6px 10px", fontSize: "12px", backgroundColor: "transparent", color: "var(--body)", borderRadius: "16px" }}
                  >
                    {s}
                  </button>
                ))}
              </div>
              <div style={{ display: "grid", gridTemplateColumns: (hasTool("n8n") && String((selectedAgent?.builderState || {}).n8n_workflow || "").trim()) ? "1fr 1fr" : "1fr", gap: "20px", marginBottom: "30px" }}>
                <div style={{ border: "1px solid var(--seam)", padding: "20px", borderRadius: "6px" }}>
                  <h3 style={{ fontSize: "16px", color: "var(--bright)", marginBottom: "12px" }}>🚀 Run Agent</h3>
                  <p style={{ fontSize: "13px", color: "var(--dim)", marginBottom: "16px" }}>Preview the plan built from your prompt, then run</p>
                  <button
                    onClick={async () => {
                      const st = selectedAgent?.builderState || {};
                      const promptText = st.prompt || automationPrompt || "";
                      await showApprovalModal(promptText);
                    }}
                    style={{
                      width: "100%",
                      border: "1px solid var(--seam)",
                      padding: "12px 16px",
                      backgroundColor: "var(--graphite)",
                      color: "var(--bright)",
                      fontSize: "14px",
                      cursor: "pointer",
                    }}
                  >
                    ▶️ Preview & Run
                  </button>
                  <label style={{ display: "flex", alignItems: "center", gap: "6px", marginTop: "10px", fontSize: "12px", color: "var(--body)" }}>
                    <input
                      type="checkbox"
                      checked={!!(selectedAgent?.builderState || {}).agentRunBrowserOnly}
                      onChange={(e) => setBuilderState(selectedAgentId, { agentRunBrowserOnly: e.target.checked })}
                    />
                    Restrict to browser tools
                  </label>
                </div>
                {(hasTool("n8n") && String((selectedAgent?.builderState || {}).n8n_workflow || "").trim()) ? (
                  <div style={{ border: "1px solid var(--seam)", padding: "20px", borderRadius: "6px" }}>
                    <h3 style={{ fontSize: "16px", color: "var(--bright)", marginBottom: "12px" }}>⚙️ Run Default Workflow</h3>
                    <p style={{ fontSize: "13px", color: "var(--dim)", marginBottom: "12px" }}>{String((selectedAgent?.builderState || {}).n8n_workflow || "")}</p>
                    <button
                      onClick={async () => {
                        const wf = String((selectedAgent?.builderState || {}).n8n_workflow || "").trim();
                        if (!wf) return;
                        try {
                          setAgentFields(selectedAgentId, { state: "running" });
                          const plan = [{ action: "n8n.run_workflow", workflow: wf, input: {} }];
                          const result = await onRunAgent(selectedAgentId, `Run workflow ${wf}`, undefined, plan);
                          applyAgentRuntimeFromBackend(result?.agent);
                          if (result?.success === false) {
                            setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
                            appendAgentConsole(selectedAgentId, "ERROR", String(result?.error || "n8n run failed"));
                            setToastStatus("n8n failed");
                          } else {
                            const rid = String(result?.run_id || "").trim();
                            setAgentFields(selectedAgentId, { state: "running", activeRunId: rid || "" });
                            appendAgentConsole(selectedAgentId, "INFO", `Workflow started${rid ? ` (${rid})` : ""}`);
                            setToastStatus("n8n started");
                          }
                          window.setTimeout(() => setToastStatus(""), 1200);
                        } catch (error) {
                          setAgentFields(selectedAgentId, { state: "error" });
                          appendAgentConsole(selectedAgentId, "ERROR", `n8n run error: ${error.message}`);
                          setToastStatus("n8n run error");
                          window.setTimeout(() => setToastStatus(""), 1500);
                        }
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "12px 16px" }}
                    >
                      [RUN WORKFLOW]
                    </button>
                  </div>
                ) : null}
              </div>

              <div style={{ border: "1px solid var(--seam)", padding: "20px", borderRadius: "6px", marginBottom: "20px" }}>
                <h3 style={{ fontSize: "16px", color: "var(--bright)", marginBottom: "12px" }}>📝 Describe Your Task</h3>
                <textarea
                  value={selectedAgent?.builderState?.prompt || ""}
                  onChange={(e) => setBuilderState(selectedAgentId, { prompt: e.target.value })}
                  placeholder="Describe what you want the agent to do..."
                  rows={3}
                  style={{
                    width: "100%",
                    border: "1px solid var(--seam)",
                    padding: "12px",
                    backgroundColor: "transparent",
                    color: "var(--bright)",
                    fontFamily: "var(--font-mono)",
                    marginBottom: "12px",
                    resize: "vertical",
                  }}
                />
                <div style={{ display: "flex", gap: "10px" }}>
                  <button
                    onClick={async () => {
                      const st = selectedAgent?.builderState || {};
                      const promptText = st.prompt || "";
                      await showApprovalModal(promptText);
                    }}
                    style={{
                      border: "1px solid var(--seam)",
                      padding: "10px 16px",
                      backgroundColor: "var(--graphite)",
                      color: "var(--bright)",
                      fontSize: "14px",
                      cursor: "pointer",
                    }}
                  >
                    ▶️ Run Prompt
                  </button>
                  <button
                    onClick={async () => {
                      const st = selectedAgent?.builderState || {};
                      await captureConsoleForAgent(selectedAgentId, "Generate", async () => onGenerateAutomationCommand());
                    }}
                    style={{
                      border: "1px solid var(--seam)",
                      padding: "10px 16px",
                      backgroundColor: "transparent",
                      color: "var(--bright)",
                      fontSize: "14px",
                      cursor: "pointer",
                    }}
                  >
                    🔧 Generate Command
                  </button>
                </div>
                <div style={{ marginTop: "12px", borderTop: "1px dashed var(--seam)", paddingTop: "12px" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: "8px", marginBottom: "8px" }}>
                    <input
                      type="checkbox"
                      checked={!!((selectedAgent?.builderState || {}).uiScheduleLater)}
                      onChange={(e) => setBuilderState(selectedAgentId, { uiScheduleLater: e.target.checked })}
                    />
                    <div style={{ fontSize: "12px", color: "var(--body)" }}>Schedule for later</div>
                  </div>
                  {((selectedAgent?.builderState || {}).uiScheduleLater) ? (
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: "8px", alignItems: "center", marginBottom: "10px" }}>
                      <div>
                        <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "4px" }}>Date</div>
                        <input
                          type="date"
                          value={String((selectedAgent?.builderState || {}).uiScheduleDate || "")}
                          onChange={(e) => setBuilderState(selectedAgentId, { uiScheduleDate: e.target.value })}
                          style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                        />
                      </div>
                      <div>
                        <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "4px" }}>Time</div>
                        <input
                          type="time"
                          value={String((selectedAgent?.builderState || {}).uiScheduleTime || "")}
                          onChange={(e) => setBuilderState(selectedAgentId, { uiScheduleTime: e.target.value })}
                          style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                        />
                      </div>
                      <div>
                        <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "4px" }}>Repeat (mins)</div>
                        <input
                          type="number"
                          min={0}
                          value={Number((selectedAgent?.builderState || {}).uiScheduleRepeatMins || 0)}
                          onChange={(e) => setBuilderState(selectedAgentId, { uiScheduleRepeatMins: Math.max(0, Number(e.target.value) || 0) })}
                          style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                        />
                      </div>
                    </div>
                  ) : null}
                  <div style={{ display: "flex", gap: "8px" }}>
                    <button
                      onClick={async () => {
                        const st = selectedAgent?.builderState || {};
                        const promptText = String(st.prompt || "").trim();
                        if (!promptText) {
                          appendAgentConsole(selectedAgentId, "ERROR", "Prompt required for scheduling");
                          setToastStatus("Prompt required");
                          window.setTimeout(() => setToastStatus(""), 1200);
                          return;
                        }
                        let runAt = undefined;
                        let repeatSec = undefined;
                        if (st.uiScheduleLater) {
                          const d = String(st.uiScheduleDate || "");
                          const t = String(st.uiScheduleTime || "");
                          if (d && t) {
                            const dt = new Date(`${d}T${t}`);
                            if (!isNaN(dt.getTime())) {
                              runAt = Math.floor(dt.getTime() / 1000);
                            }
                          }
                          const mins = Number(st.uiScheduleRepeatMins || 0);
                          if (mins > 0) {
                            repeatSec = Math.floor(mins * 60);
                          }
                        }
                        if (!runAt) {
                          appendAgentConsole(selectedAgentId, "INFO", "Scheduling now (no date/time set)");
                        }
                        try {
                          if (typeof onEnqueueAgentTask === "function") {
                            await onEnqueueAgentTask(selectedAgentId, promptText, 5, 1, runAt, repeatSec);
                            appendAgentConsole(selectedAgentId, "SUCCESS", runAt ? "Task scheduled." : "Task enqueued.");
                            setToastStatus(runAt ? "Scheduled" : "Enqueued");
                            window.setTimeout(() => setToastStatus(""), 1200);
                          }
                        } catch (error) {
                          appendAgentConsole(selectedAgentId, "ERROR", `Schedule failed: ${String(error?.message || error)}`);
                          setToastStatus("Schedule failed");
                          window.setTimeout(() => setToastStatus(""), 1500);
                        }
                      }}
                      style={{ border: "1px solid var(--seam)", padding: "10px 12px" }}
                    >
                      🗓️ Schedule Task
                    </button>
                  </div>
                </div>
              </div>
              <div style={{ border: "1px solid var(--seam)", padding: "20px", borderRadius: "6px", marginBottom: "20px" }}>
                <h3 style={{ fontSize: "16px", color: "var(--bright)", marginBottom: "12px" }}>🔎 Research + Report</h3>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px", marginBottom: "12px" }}>
                  <div>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Max sources</div>
                    <input
                      type="number"
                      min={1}
                      max={5}
                      value={(selectedAgent?.builderState?.researchMaxResults ?? 3)}
                      onChange={(e) => setBuilderState(selectedAgentId, { researchMaxResults: Math.max(1, Math.min(5, Number(e.target.value) || 3)) })}
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                  </div>
                  <div>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Report format</div>
                    <select
                      value={(selectedAgent?.builderState?.reportFormat || "rtf")}
                      onChange={(e) => setBuilderState(selectedAgentId, { reportFormat: e.target.value })}
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)" }}
                    >
                      <option value="rtf">rtf</option>
                      <option value="md">md</option>
                      <option value="txt">txt</option>
                    </select>
                  </div>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "12px", marginBottom: "12px" }}>
                  <div>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Report title</div>
                    <input
                      value={(selectedAgent?.builderState?.reportTitle || "")}
                      onChange={(e) => setBuilderState(selectedAgentId, { reportTitle: e.target.value })}
                      placeholder="Title (optional)"
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                  </div>
                  <div>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Save path</div>
                    <input
                      value={(selectedAgent?.builderState?.reportOutputPath || "")}
                      onChange={(e) => setBuilderState(selectedAgentId, { reportOutputPath: e.target.value })}
                      placeholder="Leave blank for default"
                      style={{ border: "1px solid var(--seam)", padding: "6px 8px", width: "100%", background: "transparent", color: "var(--bright)", fontFamily: "var(--font-mono)" }}
                    />
                  </div>
                </div>
                <label style={{ display: "flex", alignItems: "center", gap: "8px", marginBottom: "14px", fontSize: "12px", color: "var(--body)" }}>
                  <input
                    type="checkbox"
                    checked={!!(selectedAgent?.builderState?.reportOpen ?? true)}
                    onChange={(e) => setBuilderState(selectedAgentId, { reportOpen: e.target.checked })}
                  />
                  Open report after save
                </label>
                <div style={{ display: "flex", gap: "12px" }}>
                  <button
                    onClick={async () => {
                      const st = selectedAgent?.builderState || {};
                      const promptText = (st.prompt || automationPrompt || "").trim();
                      if (!promptText) {
                        appendAgentConsole(selectedAgentId, "ERROR", "Prompt is required");
                        setToastStatus("Prompt required");
                        window.setTimeout(() => setToastStatus(""), 1200);
                        return;
                      }
                      const query = promptText;
                      const maxResults = Math.max(1, Math.min(5, Number(st.researchMaxResults || 3)));
                      const title = (st.reportTitle || "").trim() || promptText.slice(0, 60);
                      const fmt = (st.reportFormat || "rtf").trim() || "rtf";
                      const outputPath = (st.reportOutputPath || "").trim();
                      const plan = [
                        { action: "skill.research_web", query, max_results: maxResults },
                        {
                          action: "skill.write_report",
                          title,
                          summary: "{{last_result}}",
                          format: fmt,
                          open: st.reportOpen !== false,
                          ...(outputPath ? { output_path: outputPath } : {}),
                        },
                      ];
                      setMode("timeline");
                      setAgentFields(selectedAgentId, { state: "running" });
                      try {
                        const result = await onRunAgent(selectedAgentId, promptText, undefined, plan);
                        applyAgentRuntimeFromBackend(result?.agent);
                        if (result?.success === false) {
                          setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
                          appendAgentConsole(selectedAgentId, "ERROR", String(result.error || "Run failed"));
                          setToastStatus("Run failed");
                        } else {
                          const rid = String(result?.run_id || "").trim();
                          setAgentFields(selectedAgentId, { state: "running", activeRunId: rid || "" });
                          appendAgentConsole(selectedAgentId, "INFO", `Run started${rid ? ` (${rid})` : ""}`);
                          setToastStatus("Run started");
                        }
                      } catch (error) {
                        setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
                        appendAgentConsole(selectedAgentId, "ERROR", `Run error: ${error.message}`);
                        setToastStatus("Run error");
                      } finally {
                        window.setTimeout(() => setToastStatus(""), 1500);
                      }
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "10px 14px" }}
                  >
                    [RUN RESEARCH + REPORT]
                  </button>
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: "15px" }}>
                <button
                  onClick={async () => {
                    await captureConsoleForAgent(selectedAgentId, "Test", async () => {
                      const st = selectedAgent?.builderState || {};
                      const testPrompt = st.prompt || automationPrompt || `[TEST] ${selectedAgent?.name || ""}`;
                      setAgentFields(selectedAgentId, { state: "running" });
                      const result = await onRunAgent(selectedAgentId, testPrompt);
                      applyAgentRuntimeFromBackend(result?.agent);
                      if (result?.success === false) {
                        setAgentFields(selectedAgentId, { state: "error", activeRunId: "" });
                      } else {
                        const rid = String(result?.run_id || "").trim();
                        setAgentFields(selectedAgentId, { state: "running", activeRunId: rid || "" });
                        if (rid) {
                          appendAgentConsole(selectedAgentId, "INFO", `Run started (${rid})`);
                        }
                      }
                    });
                  }}
                  style={{
                    border: "1px solid var(--seam)",
                    padding: "12px 16px",
                    backgroundColor: "transparent",
                    color: "var(--bright)",
                    fontSize: "13px",
                    cursor: "pointer",
                  }}
                >
                  🧪 Test
                </button>
                <button
                  onClick={async () => {
                    if (typeof onSaveAgent === "function") {
                      try {
                        const result = await onSaveAgent(serializeAgentForBackend(selectedAgent));
                        applyAgentRuntimeFromBackend(result?.agent);
                        appendAgentConsole(selectedAgentId, "SUCCESS", "Agent saved.");
                      } catch (error) {
                        appendAgentConsole(selectedAgentId, "ERROR", `Save failed: ${String(error?.message || error)}`);
                      }
                    }
                  }}
                  style={{
                    border: "1px solid var(--seam)",
                    padding: "12px 16px",
                    backgroundColor: "transparent",
                    color: "var(--bright)",
                    fontSize: "13px",
                    cursor: "pointer",
                  }}
                >
                  💾 Save
                </button>
                <button
                  onClick={() => setMode("console")}
                  style={{
                    border: "1px solid var(--seam)",
                    padding: "12px 16px",
                    backgroundColor: "transparent",
                    color: "var(--bright)",
                    fontSize: "13px",
                    cursor: "pointer",
                  }}
                >
                  📋 View Console
                </button>
              </div>
            </div>
          </div>
        ) : mode === "timeline" ? (
          <div style={{ flex: 1, padding: "20px", overflowY: "auto" }}>
            {(() => {
              const runs = selectedAgent && typeof selectedAgent.timelineRuns === "object" && selectedAgent.timelineRuns ? selectedAgent.timelineRuns : {};
              const activeRid = String(selectedAgent?.activeRunId || "").trim();
              const keys = Object.keys(runs || {});
              const rid = activeRid || (keys.length > 0 ? keys[keys.length - 1] : "");
              const run = rid ? runs[rid] : null;
              if (!run) {
                return (
                  <div style={{ maxWidth: "900px", margin: "0 auto" }}>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "10px" }}>Execution Timeline</div>
                    <div style={{ border: "1px solid var(--seam)", padding: "14px", borderRadius: "6px", color: "var(--dim)" }}>
                      No run timeline yet. Start a run to see live progress here.
                    </div>
                  </div>
                );
              }

              const steps = Array.isArray(run.steps) ? run.steps : [];
              const status = String(run.status || "running");
              const headerColor = status === "done" ? "var(--green-ok)" : status === "error" ? "var(--red-err)" : status === "canceled" ? "var(--dim)" : "var(--amber)";
              const statusLabel = status === "done" ? "Completed" : status === "error" ? "Failed" : status === "canceled" ? "Canceled" : "Running";

              return (
                <div style={{ maxWidth: "900px", margin: "0 auto" }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "12px", marginBottom: "12px" }}>
                    <div>
                      <div style={{ fontSize: "12px", color: "var(--dim)" }}>Execution Timeline</div>
                      <div style={{ fontSize: "14px", color: headerColor, fontFamily: "var(--font-mono)" }}>{statusLabel}</div>
                    </div>
                    <div style={{ display: "flex", gap: "8px" }}>
                      <button onClick={() => setMode("console")} style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}>
                        📋 Console
                      </button>
                      {String(selectedAgent?.activeRunId || "").trim() && typeof onCancelAgentRun === "function" ? (
                        <button
                          onClick={async () => {
                            const crid = String(selectedAgent?.activeRunId || "").trim();
                            if (!crid) return;
                            try {
                              await onCancelAgentRun(crid);
                              appendAgentConsole(selectedAgentId, "INFO", `Cancel requested (${crid})`);
                              setToastStatus("Cancel requested");
                              window.setTimeout(() => setToastStatus(""), 1500);
                            } catch (error) {
                              appendAgentConsole(selectedAgentId, "ERROR", `Cancel failed: ${String(error?.message || error)}`);
                              setToastStatus("Cancel failed");
                              window.setTimeout(() => setToastStatus(""), 1500);
                            }
                          }}
                          style={{ border: "1px solid var(--seam)", padding: "6px 10px", color: "var(--red-err)" }}
                        >
                          [CANCEL RUN]
                        </button>
                      ) : null}
                    </div>
                  </div>

                  <div style={{ border: "1px solid var(--seam)", padding: "14px", borderRadius: "6px", marginBottom: "12px" }}>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Run</div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--body)" }}>
                      <div>run_id: {String(run.run_id || "")}</div>
                      <div>goal: {String(run.goal || "").slice(0, 240)}</div>
                      {String(run.summary || "").trim() ? <div>summary: {String(run.summary || "").slice(0, 240)}</div> : null}
                    </div>
                  </div>

                  <div style={{ border: "1px solid var(--seam)", padding: "14px", borderRadius: "6px" }}>
                    <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "10px" }}>Plan</div>
                    {steps && steps.length > 0 ? (
                      <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                        {steps.map((s, i) => {
                          const st = String(s.status || "pending");
                          const idx = Number(s.step_index || 0) || i + 1;
                          const label = String(s.label || `Step ${idx}`);
                          const icon = st === "done" ? "✔" : st === "error" ? "✖" : st === "running" ? "🔄" : "⏳";
                          const color = st === "done" ? "var(--green-ok)" : st === "error" ? "var(--red-err)" : st === "running" ? "var(--amber)" : "var(--dim)";
                          return (
                            <div key={`${idx}-${label}`} style={{ border: "1px solid rgba(255,255,255,0.08)", padding: "10px", borderRadius: "6px" }}>
                              <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                                <div style={{ color, width: "18px", textAlign: "center" }}>{icon}</div>
                                <div style={{ fontSize: "13px", color: "var(--bright)" }}>{`Step ${idx}: ${label}`}</div>
                              </div>
                              {String(s.result || "").trim() ? (
                                <div style={{ marginTop: "6px", fontSize: "12px", color: "var(--body)", fontFamily: "var(--font-mono)" }}>
                                  {String(s.result || "")}
                                </div>
                              ) : null}
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div style={{ color: "var(--dim)" }}>Waiting for steps…</div>
                    )}
                  </div>
                </div>
              );
            })()}
          </div>
        ) : (
          <div style={{ flex: 1, padding: "20px", overflowY: "auto" }}>
            <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "10px" }}>Activity</div>
            <div style={{ backgroundColor: "var(--coal)", padding: "10px", fontFamily: "var(--font-mono)", fontSize: "12px", maxHeight: "260px", overflow: "auto" }}>
              {selectedConsole.length > 0 ? (
                      selectedConsole.map((line, i) => (
                        <div key={i} style={{ color: line.level === "ERROR" ? "var(--red-err)" : line.level === "SUCCESS" ? "var(--green-ok)" : "var(--body)" }}>
                          [{line.timestamp}] {line.level} {line.event_type ? `(${line.event_type}) ` : ""}{line.message}
                        </div>
                      ))
              ) : (
                <div style={{ color: "var(--dim)" }}>-- No agent entries --</div>
              )}
            </div>
            <div style={{ marginTop: "10px", border: "1px solid var(--seam)", padding: "10px" }}>
              <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Execution timeline (last run)</div>
              <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--body)" }}>
                {(() => {
                  const planEntry = (selectedAgent.console || []).slice().reverse().find((l) => l.event_type === "PLAN_CREATED");
                  const steps = (planEntry && planEntry.metadata && Array.isArray(planEntry.metadata.steps)) ? planEntry.metadata.steps : [];
                  if (!steps || steps.length === 0) return <div style={{ color: "var(--dim)" }}>-- No plan --</div>;
                  return steps.map((s, i) => {
                    const ok = !!s.success;
                    const label = `${String(s.action || "unknown")}`;
                    const info = `${ok ? "✓" : "✗"} ${label} • ${Number(s.duration_ms || 0).toFixed(0)}ms`;
                    return <div key={i} style={{ color: ok ? "var(--green-ok)" : "var(--red-err)" }}>{info}</div>;
                  });
                })()}
              </div>
            </div>
            <div style={{ marginTop: "16px" }}>
              <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "10px" }}>Global Console</div>
              <div style={{ backgroundColor: "var(--coal)", padding: "10px", fontFamily: "var(--font-mono)", fontSize: "12px", maxHeight: "220px", overflow: "auto" }}>
                {Array.isArray(automationConsole) && automationConsole.length > 0 ? (
                  automationConsole.map((line, i) => (
                    <div key={i} style={{ color: line.level === "ERROR" ? "var(--red-err)" : line.level === "SUCCESS" ? "var(--green-ok)" : "var(--body)" }}>
                      [{line.timestamp}] {line.level} {line.message}
                    </div>
                  ))
                ) : (
                  <div style={{ color: "var(--dim)" }}>-- No entries --</div>
                )}
              </div>
              <div style={{ marginTop: "12px", borderTop: "1px solid var(--seam)", paddingTop: "10px", display: "flex", gap: "10px", alignItems: "center" }}>
                <button
                  onClick={async () => {
                    if (typeof onEnqueueAgentTask === "function") {
                      await onEnqueueAgentTask(selectedAgentId, st.prompt || automationPrompt || "", 5, 2);
                      appendAgentConsole(selectedAgentId, "INFO", "Goal enqueued into task queue.");
                    }
                  }}
                  style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                >
                  [ENQUEUE GOAL]
                </button>
                <button
                  onClick={async () => {
                    if (typeof onRunCoordinatorPipeline === "function") {
                      const otherAgents = agents.filter((a) => a.id !== selectedAgentId).map((a) => a.id);
                      if (otherAgents.length > 0) {
                        const result = await onRunCoordinatorPipeline(selectedAgentId, otherAgents, st.prompt || automationPrompt || "");
                        appendAgentConsole(
                          selectedAgentId,
                          result.success ? "SUCCESS" : "ERROR",
                          `Pipeline result: ${result.result || result.error || ""}`
                        );
                      }
                    }
                  }}
                  style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                >
                  [RUN PIPELINE]
                </button>
                <button
                  onClick={async () => {
                    if (typeof onListTasks === "function") {
                      const r = await onListTasks();
                      const lines = (r.tasks || []).map((t) => ({
                        timestamp: new Date().toLocaleTimeString([], { hour12: false }),
                        level: "INFO",
                        message: `Queue #${t.index}: [${t.priority}] ${t.agent_id} → ${t.prompt}`,
                      }));
                      appendAgentConsoleLines(selectedAgentId, lines);
                      setToastStatus(r.paused ? "Queue paused" : "Queue running");
                      window.setTimeout(() => setToastStatus(""), 1200);
                    }
                  }}
                  style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                >
                  [SHOW QUEUE]
                </button>
              </div>
              <div style={{ marginTop: "10px", border: "1px solid var(--seam)", padding: "10px" }}>
                <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Task Queue Controls</div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr 1fr", gap: "8px" }}>
                  <button
                    onClick={async () => {
                      if (typeof onPauseTasks === "function") {
                        const paused = await onPauseTasks(true);
                        setToastStatus(paused ? "Queue paused" : "");
                        window.setTimeout(() => setToastStatus(""), 1200);
                      }
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                  >
                    [PAUSE]
                  </button>
                  <button
                    onClick={async () => {
                      if (typeof onPauseTasks === "function") {
                        const paused = await onPauseTasks(false);
                        setToastStatus(!paused ? "Queue resumed" : "");
                        window.setTimeout(() => setToastStatus(""), 1200);
                      }
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                  >
                    [RESUME]
                  </button>
                  <button
                    onClick={async () => {
                      if (typeof onListTasks === "function" && typeof onCancelTask === "function") {
                        const r = await onListTasks();
                        const first = (r.tasks || [])[0];
                        if (first) {
                          await onCancelTask(first.index);
                          setToastStatus(`Canceled #${first.index}`);
                          window.setTimeout(() => setToastStatus(""), 1200);
                        }
                      }
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                  >
                    [CANCEL FIRST]
                  </button>
                  <button
                    onClick={async () => {
                      if (typeof onListTasks === "function" && typeof onRetryTask === "function") {
                        const r = await onListTasks();
                        const first = (r.tasks || [])[0];
                        if (first) {
                          await onRetryTask(first.index);
                          setToastStatus(`Retry #${first.index}`);
                          window.setTimeout(() => setToastStatus(""), 1200);
                        }
                      }
                    }}
                    style={{ border: "1px solid var(--seam)", padding: "6px 10px" }}
                  >
                    [RETRY FIRST]
                  </button>
                </div>
              </div>
              <div style={{ marginTop: "10px", border: "1px solid var(--seam)", padding: "10px" }}>
                <div style={{ fontSize: "12px", color: "var(--dim)", marginBottom: "6px" }}>Pipeline Graph (last run)</div>
                <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px", color: "var(--body)" }}>
                  {(() => {
                    const steps = (selectedAgent.console || []).filter((l) => l.event_type === "COORDINATOR_STEP");
                    if (!steps || steps.length === 0) return <div style={{ color: "var(--dim)" }}>-- No pipeline steps --</div>;
                    return steps.map((l, i) => {
                      const idx = (l.metadata || {}).index ?? i + 1;
                      const text = String(l.message || "");
                      return <div key={i}>{`${idx}. ${text}`}</div>;
                    });
                  })()}
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Approval Modal */}
      {approvalModalOpen && (
        <div style={{
          position: "fixed",
          top: 0,
          left: 0,
          right: 0,
          bottom: 0,
          backgroundColor: "rgba(0, 0, 0, 0.8)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          zIndex: 1000
        }}>
          <div style={{
            backgroundColor: "var(--graphite)",
            border: "1px solid var(--seam)",
            borderRadius: "8px",
            padding: "24px",
            maxWidth: "600px",
            maxHeight: "80vh",
            overflowY: "auto",
            color: "var(--bright)"
          }}>
            <h3 style={{ fontSize: "18px", marginBottom: "16px", color: "var(--amber)" }}>
              🔍 Agent Execution Plan
            </h3>
            
            <div style={{ marginBottom: "16px" }}>
              <div style={{ fontSize: "14px", color: "var(--dim)", marginBottom: "8px" }}>Goal:</div>
              <div style={{ fontSize: "14px", fontFamily: "var(--font-mono)", backgroundColor: "rgba(0,0,0,0.3)", padding: "8px", borderRadius: "4px" }}>
                {approvalPlan?.goal || approvalPendingPrompt}
              </div>
            </div>

            <div style={{ marginBottom: "20px" }}>
              <div style={{ fontSize: "14px", color: "var(--dim)", marginBottom: "8px" }}>
                Planned Steps ({approvalPlan?.steps?.length || 0}):
              </div>
              <div style={{ maxHeight: "300px", overflowY: "auto" }}>
                {approvalPlan?.steps?.map((step, index) => (
                  <div key={index} style={{
                    padding: "8px",
                    marginBottom: "4px",
                    backgroundColor: "rgba(0,0,0,0.2)",
                    borderRadius: "4px",
                    borderLeft: "3px solid var(--amber)"
                  }}>
                    <div style={{ fontSize: "13px", fontWeight: "bold", color: "var(--bright)" }}>
                      {index + 1}. {step.action}
                    </div>
                    {step.params && Object.keys(step.params).length > 0 && (
                      <div style={{ fontSize: "12px", color: "var(--dim)", marginTop: "4px" }}>
                        Parameters: {JSON.stringify(step.params)}
                      </div>
                    )}
                  </div>
                ))}
                {!approvalPlan?.steps?.length && (
                  <div style={{ fontSize: "13px", color: "var(--dim)", textAlign: "center", padding: "20px" }}>
                    No steps generated for this prompt.
                  </div>
                )}
              </div>
            </div>

            <div style={{ display: "flex", gap: "12px", justifyContent: "flex-end" }}>
              <button
                onClick={denyPlan}
                disabled={approvalLoading}
                style={{
                  padding: "10px 20px",
                  border: "1px solid var(--seam)",
                  backgroundColor: "transparent",
                  color: "var(--bright)",
                  cursor: approvalLoading ? "not-allowed" : "pointer",
                  borderRadius: "4px",
                  fontSize: "14px"
                }}
              >
                ❌ Cancel
              </button>
              <button
                onClick={approvePlan}
                disabled={approvalLoading}
                style={{
                  padding: "10px 20px",
                  border: "1px solid var(--amber)",
                  backgroundColor: "var(--amber)",
                  color: "var(--graphite)",
                  cursor: approvalLoading ? "not-allowed" : "pointer",
                  borderRadius: "4px",
                  fontWeight: "bold",
                  fontSize: "14px"
                }}
              >
                ✅ Execute Plan
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default AutomationDomain;
