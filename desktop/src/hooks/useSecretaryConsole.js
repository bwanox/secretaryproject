import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_ONBOARDING_PROFILE,
  DEFAULT_PERSONA_VALUES,
  DOMAIN_ORDER,
  TRAIT_GROUPS,
} from "../constants/ui.js";
import { composePersonaInstruction, defaultEventPayload, formatError, nowStamp } from "../utils/format.js";

function toConversationMessages(historyRows) {
  if (!Array.isArray(historyRows)) {
    return [];
  }
  return historyRows
    .map((row, idx) => {
      const role = typeof row?.role === "string" ? row.role.trim().toLowerCase() : "";
      const text = typeof row?.content === "string" ? row.content : "";
      if (!["user", "assistant", "system"].includes(role) || !text.trim()) {
        return null;
      }
      const source = String(row?.source || "gui").trim().toLowerCase() === "voice" ? "voice" : "gui";
      const timestamp = typeof row?.timestamp === "string" && row.timestamp.trim() ? row.timestamp : nowStamp();
      return {
        id: `history_${idx}_${timestamp}_${role}`,
        role,
        source,
        status: "complete",
        timestamp,
        text,
        execution: row?.execution,
      };
    })
    .filter(Boolean);
}

const REQUIRED_ONBOARDING_FIELDS = ["name", "goals", "routine", "focus", "tone"];

function normalizeOnboardingProfile(rawProfile) {
  const profile = {
    ...DEFAULT_ONBOARDING_PROFILE,
    ...(rawProfile || {}),
  };
  return {
    name: String(profile.name || "").trim(),
    goals: String(profile.goals || "").trim(),
    routine: String(profile.routine || "").trim(),
    focus: String(profile.focus || "").trim(),
    tone: String(profile.tone || DEFAULT_ONBOARDING_PROFILE.tone)
      .trim()
      .toLowerCase(),
  };
}

function isOnboardingComplete(profile, completedFlag = false) {
  if (!completedFlag) {
    return false;
  }
  return REQUIRED_ONBOARDING_FIELDS.every((field) => String(profile?.[field] || "").trim());
}

const VOICE_KEY_STORAGE_KEY = "secretary_voice_picovoice_key";
const VOICE_BACKGROUND_STORAGE_KEY = "secretary_voice_background";
const VOICE_SPEAK_REPLY_STORAGE_KEY = "secretary_voice_speak_reply";
const DEFAULT_ASSISTANT_PERSONA_MODES = [
  { id: "default", label: "Default", description: "Balanced secretary behavior from your base trait profile." },
];

function useSecretaryConsole() {
  const bridgeApi = window.secretaryApi;
  const monitorRef = useRef(null);
  const assistantRequestRef = useRef(null);
  const activeAssistantMessageRef = useRef(null);
  const previousDomainRef = useRef("overview");
  const backgroundVoiceInitRef = useRef(false);

  const [activeDomain, setActiveDomain] = useState("overview");
  const [startupError, setStartupError] = useState("");
  const [bannerError, setBannerError] = useState("");
  const [onboardingProfile, setOnboardingProfile] = useState(DEFAULT_ONBOARDING_PROFILE);
  const [onboardingCompleted, setOnboardingCompleted] = useState(false);
  const [onboardingPersistent, setOnboardingPersistent] = useState(true);
  const [onboardingOpen, setOnboardingOpen] = useState(false);
  const [onboardingBusy, setOnboardingBusy] = useState(false);
  const [onboardingStatus, setOnboardingStatus] = useState("");

  const [health, setHealth] = useState({
    LLM: false,
    PostgreSQL: false,
    Qdrant: false,
  });
  const [runtime, setRuntime] = useState({
    event_bus_running: false,
    queue_depth: 0,
    last_event: "-",
    event_count: 0,
  });
  const [activity, setActivity] = useState([]);

  const [prompt, setPrompt] = useState("");
  const [usePersona, setUsePersona] = useState(true);
  const [assistantPersonaMode, setAssistantPersonaMode] = useState("default");
  const [assistantPersonaModes, setAssistantPersonaModes] = useState(DEFAULT_ASSISTANT_PERSONA_MODES);
  const [preferredBrowser, setPreferredBrowser] = useState("auto");
  const [chromeLlmProvider, setChromeLlmProvider] = useState("gemini");
  const [assistantStatus, setAssistantStatus] = useState("Idle");
  const [assistantLatency, setAssistantLatency] = useState("Latency: -");
  const [assistantBusy, setAssistantBusy] = useState(false);
  const [assistantChars, setAssistantChars] = useState(0);
  const [assistantRoutingDebug, setAssistantRoutingDebug] = useState(false);
  const [assistantConversation, setAssistantConversation] = useState([]);

  const [voiceWakeWord, setVoiceWakeWord] = useState("porcupine");
  const [voiceModel, setVoiceModel] = useState("large-v3");
  const [voiceDeviceIndex, setVoiceDeviceIndex] = useState("");
  const [voicePicovoiceKey, setVoicePicovoiceKey] = useState("");
  const [voicePicovoiceKeySaved, setVoicePicovoiceKeySaved] = useState(false);
  const [voiceShowKey, setVoiceShowKey] = useState(false);
  const [voiceAutoSend, setVoiceAutoSend] = useState(true);
  const [voiceSpeakReply, setVoiceSpeakReply] = useState(false);
  const [voiceRunning, setVoiceRunning] = useState(false);
  const [voiceStatus, setVoiceStatus] = useState("Voice idle");
  const [voicePendingCount, setVoicePendingCount] = useState(0);
  const [voiceTranscript, setVoiceTranscript] = useState([]);
  const [voiceBackgroundEnabled, setVoiceBackgroundEnabled] = useState(false);

  const [appName, setAppName] = useState("Google Chrome");
  const [pageUrl, setPageUrl] = useState("https://www.google.com");
  const [searchQuery, setSearchQuery] = useState("latest AI secretary tooling");
  const [automationStatus, setAutomationStatus] = useState("Idle");
  const [autoOpenStatus, setAutoOpenStatus] = useState("Idle");
  const [autoPageStatus, setAutoPageStatus] = useState("Idle");
  const [autoSearchStatus, setAutoSearchStatus] = useState("Idle");
  const [automationConsole, setAutomationConsole] = useState([]);
  const [automationPrompt, setAutomationPrompt] = useState("");
  const [automationCommandJson, setAutomationCommandJson] = useState("");
  const [automationCommandName, setAutomationCommandName] = useState("Custom automation");
  const [automationGenerateStatus, setAutomationGenerateStatus] = useState("");
  const [automationClarifications, setAutomationClarifications] = useState([]);

  const [eventType, setEventType] = useState("USER_SPOKE");
  const [eventPayloadText, setEventPayloadText] = useState(defaultEventPayload());
  const [eventAutoscroll, setEventAutoscroll] = useState(true);
  const [eventMonitorLines, setEventMonitorLines] = useState([]);
  const [eventMonitorEntries, setEventMonitorEntries] = useState([]);

  const [personaUsername, setPersonaUsername] = useState("default");
  const [personaStatus, setPersonaStatus] = useState("Not loaded");
  const [personaDirty, setPersonaDirty] = useState(false);
  const [traitValues, setTraitValues] = useState({ ...DEFAULT_PERSONA_VALUES });
  const [personaPreview, setPersonaPreview] = useState(composePersonaInstruction(DEFAULT_PERSONA_VALUES));

  const [logLimit, setLogLimit] = useState(50);
  const [logStatus, setLogStatus] = useState("Idle");
  const [logRows, setLogRows] = useState([]);
  const [selectedLogMetadata, setSelectedLogMetadata] = useState("");

  const [memoryLimit, setMemoryLimit] = useState(200);
  const [memorySearch, setMemorySearch] = useState("");
  const [memoryRole, setMemoryRole] = useState("all");
  const [memorySource, setMemorySource] = useState("all");
  const [memoryKind, setMemoryKind] = useState("all");
  const [memoryCategory, setMemoryCategory] = useState("");
  const [memoryStatus, setMemoryStatus] = useState("Idle");
  const [memoryPersistent, setMemoryPersistent] = useState(true);
  const [memoryRows, setMemoryRows] = useState([]);
  const [memoryInsight, setMemoryInsight] = useState("");
  const [activeInsights, setActiveInsights] = useState(null);
  const [prediction, setPrediction] = useState("");
  const [userState, setUserState] = useState(null);
  const [innerDialogue, setInnerDialogue] = useState("");
  const [calendarSummary, setCalendarSummary] = useState(null);
  const [procedureRows, setProcedureRows] = useState([]);
  const [performanceTrend, setPerformanceTrend] = useState(null);
  const [procedureStatus, setProcedureStatus] = useState("Idle");
  const [memoryIntensity, setMemoryIntensity] = useState("balanced"); // "minimal", "balanced", "deep"
  const [selectedMemoryEntry, setSelectedMemoryEntry] = useState(null);

  const navEntries = useMemo(() => DOMAIN_ORDER, []);

  const invoke = useCallback(
    async (method, params = {}) => {
      if (!bridgeApi || typeof bridgeApi.invoke !== "function") {
        throw new Error("Bridge API unavailable. Start this app via Electron.");
      }
      return bridgeApi.invoke(method, params);
    },
    [bridgeApi]
  );

  const openExternal = useCallback(
    async (url) => {
      if (!bridgeApi || typeof bridgeApi.openExternal !== "function") {
        throw new Error("External links are unavailable in browser mode.");
      }
      return bridgeApi.openExternal(url);
    },
    [bridgeApi]
  );

  const pickLocalPath = useCallback(
    async (kind = "file") => {
      if (!bridgeApi || typeof bridgeApi.pickLocalPath !== "function") {
        throw new Error("Local file picker is unavailable in browser mode.");
      }
      return bridgeApi.pickLocalPath({ kind });
    },
    [bridgeApi]
  );

  const isAppFocused = useCallback(async () => {
    if (!bridgeApi || typeof bridgeApi.isAppFocused !== "function") {
      return { focused: true };
    }
    return bridgeApi.isAppFocused();
  }, [bridgeApi]);

  const openWidget = useCallback(async () => {
    if (!bridgeApi || typeof bridgeApi.openWidget !== "function") {
      throw new Error("Widget controls are unavailable in browser mode.");
    }
    return bridgeApi.openWidget();
  }, [bridgeApi]);

  const closeWidget = useCallback(async () => {
    if (!bridgeApi || typeof bridgeApi.closeWidget !== "function") {
      throw new Error("Widget controls are unavailable in browser mode.");
    }
    return bridgeApi.closeWidget();
  }, [bridgeApi]);

  const showMainWindow = useCallback(async () => {
    if (!bridgeApi || typeof bridgeApi.showMainWindow !== "function") {
      throw new Error("Window controls are unavailable in browser mode.");
    }
    return bridgeApi.showMainWindow();
  }, [bridgeApi]);

  const appendActivity = useCallback((entry) => {
    setActivity((prev) => {
      const next = [...prev, entry];
      if (next.length > 1000) {
        return next.slice(next.length - 1000);
      }
      return next;
    });
  }, []);

  const appendAutomationConsole = useCallback((level, message) => {
    const line = {
      timestamp: nowStamp(),
      level,
      message,
    };
    setAutomationConsole((prev) => {
      const last = prev.length > 0 ? prev[prev.length - 1] : null;
      if (last && last.level === line.level && last.message === line.message) {
        const bumped = {
          ...last,
          count: typeof last.count === "number" ? last.count + 1 : 2,
          timestamp: line.timestamp,
        };
        const next = prev.slice(0, prev.length - 1);
        next.push(bumped);
        return next;
      }
      const next = [...prev, line];
      if (next.length > 800) {
        return next.slice(next.length - 800);
      }
      return next;
    });
  }, []);

  const appendEventMonitor = useCallback((line) => {
    setEventMonitorLines((prev) => {
      const next = [...prev, line];
      if (next.length > 1000) {
        return next.slice(next.length - 1000);
      }
      return next;
    });
  }, []);
  const appendEventEntry = useCallback((entry) => {
    setEventMonitorEntries((prev) => {
      const next = [...prev, entry];
      if (next.length > 1000) {
        return next.slice(next.length - 1000);
      }
      return next;
    });
  }, []);

  const appendVoiceLine = useCallback((kind, text) => {
    const line = {
      timestamp: nowStamp(),
      kind,
      text,
    };
    setVoiceTranscript((prev) => {
      const next = [...prev, line];
      if (next.length > 600) {
        return next.slice(next.length - 600);
      }
      return next;
    });
  }, []);

  const appendConversationMessage = useCallback((message) => {
    setAssistantConversation((prev) => {
      const next = [
        ...prev,
        {
          id: message.id || `msg_${Date.now()}_${Math.random().toString(16).slice(2)}`,
          role: message.role || "assistant",
          source: message.source || "gui",
          status: message.status || "complete",
          timestamp: message.timestamp || nowStamp(),
          text: message.text || "",
          routing: message.routing,
          execution: message.execution,
        },
      ];
      if (next.length > 500) {
        return next.slice(next.length - 500);
      }
      return next;
    });
  }, []);

  const appendAssistantChunk = useCallback((messageId, chunk, source = "gui", execution = undefined) => {
    setAssistantConversation((prev) => {
      let found = false;
      const next = prev.map((message) => {
        if (message.id !== messageId) {
          return message;
        }
        found = true;
        return {
          ...message,
          role: "assistant",
          source,
          status: "streaming",
          text: `${message.text || ""}${chunk || ""}`,
          execution: execution ?? message.execution,
        };
      });

      if (!found) {
        next.push({
          id: messageId,
          role: "assistant",
          source,
          status: "streaming",
          timestamp: nowStamp(),
          text: chunk || "",
          execution,
        });
      }

      if (next.length > 500) {
        return next.slice(next.length - 500);
      }
      return next;
    });
  }, []);

  const finalizeAssistantMessage = useCallback(
    (messageId, text, source = "gui", status = "complete", routing = undefined, execution = undefined) => {
    setAssistantConversation((prev) => {
      let found = false;
      const next = prev.map((message) => {
        if (message.id !== messageId) {
          return message;
        }
        found = true;
        return {
          ...message,
          role: "assistant",
          source,
          status: status || "complete",
          text: text || message.text || "",
          routing: routing ?? message.routing,
          execution: execution ?? message.execution,
        };
      });

      if (!found) {
        next.push({
          id: messageId,
          role: "assistant",
          source,
          status: status || "complete",
          timestamp: nowStamp(),
          text: text || "",
          routing,
          execution,
        });
      }

      if (next.length > 500) {
        return next.slice(next.length - 500);
      }
      return next;
    });
  }, []);

  const applyOnboardingState = useCallback((payload, openWhenIncomplete = true) => {
    const normalizedProfile = normalizeOnboardingProfile(payload?.profile);
    const completed = isOnboardingComplete(normalizedProfile, Boolean(payload?.completed));
    const persistent = Boolean(payload?.persistent ?? true);
    setOnboardingProfile(normalizedProfile);
    setOnboardingCompleted(completed);
    setOnboardingPersistent(persistent);
    if (completed) {
      setOnboardingOpen(false);
    } else if (openWhenIncomplete) {
      setOnboardingOpen(true);
    }
  }, []);

  useEffect(() => {
    if (!eventAutoscroll || !monitorRef.current) {
      return;
    }
    monitorRef.current.scrollTop = monitorRef.current.scrollHeight;
  }, [eventMonitorLines, eventAutoscroll]);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(VOICE_KEY_STORAGE_KEY);
      if (saved && saved.trim()) {
        setVoicePicovoiceKey(saved.trim());
        setVoicePicovoiceKeySaved(true);
      }
    } catch (_error) {
      // Local storage may be unavailable in restricted environments.
    }
  }, []);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(VOICE_SPEAK_REPLY_STORAGE_KEY);
      if (saved !== null) {
        setVoiceSpeakReply(saved === "true");
      } else {
        setVoiceSpeakReply(true);
        window.localStorage.setItem(VOICE_SPEAK_REPLY_STORAGE_KEY, "true");
      }
    } catch (_error) {
      setVoiceSpeakReply(true);
    }
  }, []);

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(VOICE_BACKGROUND_STORAGE_KEY);
      if (saved !== null) {
        setVoiceBackgroundEnabled(saved === "true");
      } else {
        setVoiceBackgroundEnabled(true);
        window.localStorage.setItem(VOICE_BACKGROUND_STORAGE_KEY, "true");
      }
    } catch (_error) {
      // Local storage may be unavailable in restricted environments.
      setVoiceBackgroundEnabled(true);
    }
  }, []);

  useEffect(() => {
    let disposed = false;

    const boot = async () => {
      try {
        const initial = await invoke("get_state", {});
        if (disposed) {
          return;
        }

        if (initial.health) {
          setHealth(initial.health);
        }
        if (initial.runtime) {
          setRuntime(initial.runtime);
        }
        if (Array.isArray(initial.activity)) {
          setActivity(initial.activity);
        }

        if (initial.assistant) {
          setUsePersona(Boolean(initial.assistant.use_persona ?? true));
          setAssistantPersonaMode(String(initial.assistant.persona_mode || "default"));
          if (Array.isArray(initial.assistant.persona_modes) && initial.assistant.persona_modes.length > 0) {
            setAssistantPersonaModes(initial.assistant.persona_modes);
          }
          setPreferredBrowser(String(initial.assistant.preferred_browser || "auto"));
          setChromeLlmProvider(String(initial.assistant.chrome_llm_provider || "gemini"));
          setAssistantBusy(Boolean(initial.assistant.running));
          setAssistantRoutingDebug(Boolean(initial.assistant.routing_debug ?? false));
          setMemoryPersistent(Boolean(initial.assistant.memory_persistent ?? true));
          const persistedMessages = toConversationMessages(initial.assistant.recent_history);
          if (persistedMessages.length > 0) {
            setAssistantConversation(persistedMessages);
            const lastAssistantMessage = [...persistedMessages].reverse().find((message) => message.role === "assistant");
            setAssistantChars((lastAssistantMessage?.text || "").length);
          } else {
            setAssistantChars((initial.assistant.last_response || "").length);
            if (initial.assistant.last_response) {
              setAssistantConversation([
                {
                  id: "assistant_bootstrap",
                  role: "assistant",
                  source: "gui",
                  status: "complete",
                  timestamp: nowStamp(),
                  text: initial.assistant.last_response,
                },
              ]);
            }
          }
        }

        if (initial.voice) {
          setVoiceRunning(Boolean(initial.voice.running));
          setVoiceStatus(initial.voice.status || "Voice idle");
          setVoicePendingCount(Number(initial.voice.pending_count || 0));
          setVoiceAutoSend(Boolean(initial.voice.auto_send ?? true));
          setVoiceSpeakReply(Boolean(initial.voice.speak_reply ?? false));
        }

        if (initial.persona_defaults) {
          setTraitValues(initial.persona_defaults);
          setPersonaPreview(composePersonaInstruction(initial.persona_defaults));
        }

        if (initial.onboarding) {
          applyOnboardingState(initial.onboarding, true);
        } else {
          setOnboardingOpen(true);
        }
      } catch (error) {
        if (!disposed) {
          setStartupError(formatError(error));
        }
      }
    };

    boot();
    return () => {
      disposed = true;
    };
  }, [applyOnboardingState, invoke]);

  const handleBridgeEvent = useCallback(
    async (payload) => {
      if (!payload || typeof payload !== "object") {
        return;
      }

      const { event, data } = payload;
      if (!event) {
        return;
      }

      switch (event) {
        case "activity": {
          appendActivity(data);
          return;
        }
        case "runtime_metrics": {
          setRuntime((prev) => ({ ...prev, ...(data || {}) }));
          return;
        }
        case "event_received": {
          setRuntime((prev) => ({ ...prev, ...(data.runtime || {}) }));
          if (typeof data.count === "number") {
            setRuntime((prev) => ({ ...prev, event_count: data.count }));
          }
          const line = `[${data.timestamp}] ${data.event_type}  ${JSON.stringify(data.payload ?? {})}`;
          appendEventMonitor(line);
          appendEventEntry({
            timestamp: data.timestamp,
            type: data.event_type,
            payload: data.payload ?? {},
          });
          return;
        }
        case "health_check_complete": {
          const nextHealth = {};
          for (const [service, result] of Object.entries(data.results || {})) {
            nextHealth[service] = Boolean(result.ok);
          }
          setHealth((prev) => ({ ...prev, ...nextHealth }));
          return;
        }
        case "assistant_status": {
          const running = Boolean(data.running);
          setAssistantBusy(running);
          setAssistantStatus(running ? "Running" : "Idle");
          const source = data.source || "gui";
          if (running) {
            if (source === "voice" && !data.request_id) {
              if (!activeAssistantMessageRef.current) {
                const messageId = `assistant_voice_${Date.now()}_${Math.random().toString(16).slice(2)}`;
                activeAssistantMessageRef.current = messageId;
                appendConversationMessage({
                  id: messageId,
                  role: "assistant",
                  source: "voice",
                  status: "streaming",
                  text: "",
                });
              }
            } else if (data.request_id) {
              activeAssistantMessageRef.current = `assistant_${data.request_id}`;
            }
          }
          return;
        }
        case "assistant_chunk": {
          const expected = assistantRequestRef.current;
          const chunkRequestId = data.request_id ?? null;
          if (chunkRequestId && expected && chunkRequestId !== expected && data.source !== "voice") {
            return;
          }
          let messageId;
          if (chunkRequestId) {
            messageId = `assistant_${chunkRequestId}`;
            activeAssistantMessageRef.current = messageId;
          } else {
            if (!activeAssistantMessageRef.current) {
              activeAssistantMessageRef.current = `assistant_voice_${Date.now()}_${Math.random().toString(16).slice(2)}`;
            }
            messageId = activeAssistantMessageRef.current;
          }
          appendAssistantChunk(messageId, data.chunk || "", data.source || "gui", data.execution);
          return;
        }
        case "cloud_reasoning_chunk": {
          const expected = assistantRequestRef.current;
          const chunkRequestId = data.request_id ?? null;
          if (chunkRequestId && expected && chunkRequestId !== expected && data.source !== "voice") {
            return;
          }
          let messageId;
          if (chunkRequestId) {
            messageId = `assistant_${chunkRequestId}`;
            activeAssistantMessageRef.current = messageId;
          } else {
            if (!activeAssistantMessageRef.current) {
              activeAssistantMessageRef.current = `assistant_voice_${Date.now()}_${Math.random().toString(16).slice(2)}`;
            }
            messageId = activeAssistantMessageRef.current;
          }
          setAssistantConversation((prev) => {
            let found = false;
            const next = prev.map((message) => {
              if (message.id !== messageId) return message;
              found = true;
              return {
                ...message,
                role: "assistant",
                status: "streaming",
                cloud_text: `${message.cloud_text || ""}${data.chunk || ""}`,
              };
            });
            if (!found) {
              next.push({
                id: messageId,
                role: "assistant",
                source: data.source || "gui",
                status: "streaming",
                timestamp: nowStamp(),
                text: "",
                cloud_text: data.chunk || "",
              });
            }
            if (next.length > 500) return next.slice(next.length - 500);
            return next;
          });
          return;
        }
        case "assistant_complete": {
          const messageId = data.request_id ? `assistant_${data.request_id}` : activeAssistantMessageRef.current;
          if (messageId) {
            finalizeAssistantMessage(
              messageId,
              data.response || "",
              data.source || "gui",
              "complete",
              data.routing,
              data.execution
            );
          }
          if (!data.request_id) {
            activeAssistantMessageRef.current = null;
          } else if (assistantRequestRef.current === data.request_id) {
            assistantRequestRef.current = null;
          }

          setAssistantBusy(false);
          setAssistantStatus("Done");
          setAssistantLatency(`Latency: ${data.elapsed_ms ?? "-"} ms`);
          setAssistantChars(Number(data.chars ?? (data.response || "").length));
          return;
        }
        case "assistant_interrupted": {
          const messageId = data.request_id ? `assistant_${data.request_id}` : activeAssistantMessageRef.current;
          if (messageId) {
            finalizeAssistantMessage(
              messageId,
              data.response || "",
              data.source || "gui",
              "interrupted",
              data.routing,
              data.execution
            );
          }
          if (!data.request_id) {
            activeAssistantMessageRef.current = null;
          } else if (assistantRequestRef.current === data.request_id) {
            assistantRequestRef.current = null;
          }

          setAssistantBusy(false);
          setAssistantStatus("Interrupted");
          setAssistantLatency(`Latency: ${data.elapsed_ms ?? "-"} ms`);
          setAssistantChars(Number(data.chars ?? (data.response || "").length));
          return;
        }
        case "assistant_error": {
          const messageId = data.request_id ? `assistant_${data.request_id}` : activeAssistantMessageRef.current;
          const errorText = data.error || "Assistant request failed.";
          if (messageId) {
            finalizeAssistantMessage(messageId, `[Error] ${errorText}`, data.source || "gui", "failed");
          } else {
            appendConversationMessage({
              role: "system",
              source: data.source || "gui",
              status: "failed",
              text: `[Error] ${errorText}`,
            });
          }
          if (!data.request_id) {
            activeAssistantMessageRef.current = null;
          } else if (assistantRequestRef.current === data.request_id) {
            assistantRequestRef.current = null;
          }

          setAssistantBusy(false);
          setAssistantStatus("Failed");
          setAssistantLatency("Latency: failed");
          setBannerError(errorText);
          return;
        }
        case "voice_status": {
          setVoiceStatus(data.status || "Voice idle");
          return;
        }
        case "voice_started": {
          setVoiceRunning(true);
          return;
        }
        case "voice_stopped": {
          setVoiceRunning(false);
          return;
        }
        case "voice_pending": {
          setVoicePendingCount(Number(data.pending_count || 0));
          return;
        }
        case "voice_transcript": {
          appendVoiceLine("voice", data.text || "");
          if (data.text) {
            appendConversationMessage({
              id: `user_voice_${Date.now()}_${Math.random().toString(16).slice(2)}`,
              role: "user",
              source: "voice",
              status: "complete",
              text: data.text,
            });
            setPrompt(data.text);
            if (voiceBackgroundEnabled) {
              const focusState = await isAppFocused();
              if (!focusState?.focused) {
                await openWidget();
              }
            }
          }
          return;
        }
        case "voice_error": {
          appendVoiceLine("error", data.error || "Voice error");
          return;
        }
        case "audio_devices": {
          appendVoiceLine("system", "Available input devices:");
          for (const line of data.devices || []) {
            appendVoiceLine("system", line);
          }
          return;
        }
        case "automation_result": {
          appendAutomationConsole(data.success ? "SUCCESS" : "ERROR", `${data.action_name}: ${data.result}`);
          return;
        }
        case "task_agent_started": {
          const msg = data.summary || data.goal || "Agent started";
          appendAutomationConsole("INFO", msg);
          return;
        }
        case "task_agent_step": {
          const iter = data.iteration ?? "?";
          const act = data.action || "unknown";
          const p = data.params ? JSON.stringify(data.params).slice(0, 120) : "";
          appendAutomationConsole("INFO", `Step ${iter}: ${act} ${p}`);
          return;
        }
        case "task_agent_done": {
          const ok = Boolean(data.success);
          const msg = data.summary || data.goal || "Agent completed";
          appendAutomationConsole(ok ? "SUCCESS" : "ERROR", msg);
          return;
        }
        case "task_agent_stuck": {
          const reason = data.reason || "Agent stuck";
          appendAutomationConsole("ERROR", reason);
          return;
        }
        case "task_agent_max_iterations": {
          const reason = data.reason || "Max iterations reached";
          appendAutomationConsole("ERROR", reason);
          return;
        }
        case "agent_run_started": {
          const goal = data.goal || "Agent run started";
          appendAutomationConsole("INFO", goal);
          return;
        }
        case "agent_run_cancel_requested": {
          appendAutomationConsole("INFO", `Cancel requested for run ${data.run_id || ""}`.trim());
          return;
        }
        case "agent_run_canceled": {
          appendAutomationConsole("INFO", `Run canceled${data.run_id ? ` (${data.run_id})` : ""}`);
          return;
        }
        case "agent_run_done": {
          const ok = Boolean(data.success);
          const msg = data.result || data.error || "Agent run done";
          appendAutomationConsole(ok ? "SUCCESS" : "ERROR", msg);
          return;
        }
        case "context_injected": {
          const goal = data.goal || "";
          appendAutomationConsole("INFO", `Context injected for goal: ${goal.slice(0, 120)}`);
          return;
        }
        case "ACTION_EXECUTED": {
          const cmd = data.command || {};
          const act = cmd.action || "unknown";
          const res = data.result ? String(data.result).slice(0, 160) : "";
          appendAutomationConsole("INFO", `Executed: ${act} → ${res}`);
          return;
        }
        case "bridge_error":
        case "bridge_exit": {
          setBannerError(`Bridge issue: ${JSON.stringify(data)}`);
          return;
        }
        case "bridge_stderr": {
          appendActivity({
            timestamp: nowStamp(),
            message: data.message || "Bridge stderr",
            level: "error",
          });
          return;
        }
        default:
          return;
      }
    },
    [
      appendActivity,
      appendAssistantChunk,
      appendAutomationConsole,
      appendConversationMessage,
      appendEventMonitor,
      appendVoiceLine,
      finalizeAssistantMessage,
      isAppFocused,
      openWidget,
      voiceBackgroundEnabled,
    ]
  );

  useEffect(() => {
    if (!bridgeApi || typeof bridgeApi.onEvent !== "function") {
      return undefined;
    }
    const unsubscribe = bridgeApi.onEvent(handleBridgeEvent);
    return unsubscribe;
  }, [bridgeApi, handleBridgeEvent]);

  const openOnboarding = useCallback(() => {
    setOnboardingOpen(true);
    setOnboardingStatus("");
  }, []);

  const closeOnboarding = useCallback(() => {
    if (!onboardingCompleted) {
      return;
    }
    setOnboardingOpen(false);
    setOnboardingStatus("");
  }, [onboardingCompleted]);

  const saveOnboarding = useCallback(
    async (profileInput) => {
      setBannerError("");
      setOnboardingBusy(true);
      setOnboardingStatus("Saving profile...");
      try {
        const payload = normalizeOnboardingProfile(profileInput);
        const result = await invoke("onboarding_save_profile", { profile: payload });
        applyOnboardingState(result, true);
        if (result.completed) {
          if (result.persistent === false) {
            setOnboardingStatus("Setup complete (session-only until PostgreSQL is available)");
          } else {
            setOnboardingStatus("Setup complete");
          }
          setOnboardingOpen(false);
        } else {
          setOnboardingStatus("Please complete all required fields.");
          setOnboardingOpen(true);
        }
        return result;
      } catch (error) {
        const errorMessage = formatError(error);
        setOnboardingStatus("Save failed");
        setBannerError(errorMessage);
        throw error;
      } finally {
        setOnboardingBusy(false);
      }
    },
    [applyOnboardingState, invoke]
  );

  const runHealthCheck = useCallback(async () => {
    setBannerError("");
    try {
      const result = await invoke("run_health_check", {});
      const nextHealth = {};
      for (const [service, item] of Object.entries(result.results || {})) {
        nextHealth[service] = Boolean(item.ok);
      }
      setHealth((prev) => ({ ...prev, ...nextHealth }));
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const startEventBus = useCallback(async () => {
    setBannerError("");
    try {
      const result = await invoke("start_event_bus", {});
      if (result.runtime) {
        setRuntime((prev) => ({ ...prev, ...result.runtime }));
      }
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const stopEventBus = useCallback(async () => {
    setBannerError("");
    try {
      const result = await invoke("stop_event_bus", {});
      if (result.runtime) {
        setRuntime((prev) => ({ ...prev, ...result.runtime }));
      }
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const publishEvent = useCallback(async () => {
    setBannerError("");
    const eventName = eventType.trim();
    if (!eventName) {
      setBannerError("Event type is required.");
      return;
    }

    let payload;
    try {
      payload = JSON.parse(eventPayloadText || "{}");
    } catch (error) {
      setBannerError(`Invalid JSON payload: ${formatError(error)}`);
      return;
    }

    try {
      await invoke("publish_event", { event_type: eventName, payload });
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [eventPayloadText, eventType, invoke]);

  const clearEventMonitor = useCallback(() => {
    setEventMonitorLines([]);
    setRuntime((prev) => ({ ...prev, event_count: 0 }));
  }, []);

  const sendPrompt = useCallback(async () => {
    setBannerError("");
    const cleanPrompt = prompt.trim();
    if (!cleanPrompt) {
      setBannerError("Prompt is required.");
      return;
    }

    const lowerPrompt = cleanPrompt.toLowerCase();
    const automationPrefixes = ["/auto", "/automation", "auto:", "automation:"];
    const isAutomation = automationPrefixes.some((prefix) => lowerPrompt.startsWith(prefix));
    const automationPrompt = isAutomation
      ? cleanPrompt.replace(/^\/?(automation|auto)\s*:?\s*/i, "").trim()
      : "";

    const requestId = `${Date.now()}_${Math.random().toString(16).slice(2)}`;
    const userMessageId = `user_${requestId}`;
    const assistantMessageId = `assistant_${requestId}`;
    assistantRequestRef.current = requestId;
    activeAssistantMessageRef.current = assistantMessageId;
    appendConversationMessage({
      id: userMessageId,
      role: "user",
      source: "gui",
      status: "complete",
      text: cleanPrompt,
    });
    appendConversationMessage({
      id: assistantMessageId,
      role: "assistant",
      source: "gui",
      status: "streaming",
      text: "",
    });
    setPrompt("");
    setAssistantBusy(true);
    setAssistantStatus(isAutomation ? "Automation running" : "Running");
    setAssistantLatency("Latency: running...");
    setAssistantChars(0);

    try {
      if (isAutomation && automationPrompt) {
        const result = await invoke("automation_run_prompt", { prompt: automationPrompt });
        if (result.success) {
          finalizeAssistantMessage(
            assistantMessageId,
            result.result || "Automation completed.",
            "automation",
            "complete"
          );
          setAssistantStatus("Automation done");
          setAssistantLatency("Latency: -");
          setAssistantChars(Number((result.result || "").length));
        } else {
          const questions = Array.isArray(result.clarifications) ? result.clarifications : [];
          const details = questions.length
            ? `Need more detail:\n- ${questions.join("\n- ")}`
            : result.error || "Automation needs more detail.";
          finalizeAssistantMessage(assistantMessageId, details, "automation", "complete");
          setAssistantStatus("Automation needs details");
          setAssistantLatency("Latency: -");
          setAssistantChars(Number(details.length));
        }
      } else {
        const result = await invoke("ask_secretary", {
          prompt: cleanPrompt,
          use_persona: usePersona,
          persona_mode: assistantPersonaMode,
          source: "gui",
          request_id: requestId,
        });
          finalizeAssistantMessage(
            assistantMessageId,
            result.response || "",
            "gui",
            result.interrupted ? "interrupted" : "complete",
            result.routing,
            result.execution
          );
        setAssistantStatus(result.interrupted ? "Interrupted" : "Done");
        setAssistantLatency(`Latency: ${result.elapsed_ms} ms`);
        setAssistantChars(Number(result.chars ?? (result.response || "").length));
      }
    } catch (error) {
      finalizeAssistantMessage(assistantMessageId, `[Error] ${formatError(error)}`, "gui", "failed");
      setAssistantStatus("Failed");
      setAssistantLatency("Latency: failed");
      setBannerError(formatError(error));
    } finally {
      setAssistantBusy(false);
      assistantRequestRef.current = null;
      activeAssistantMessageRef.current = null;
    }
  }, [appendConversationMessage, finalizeAssistantMessage, invoke, prompt, usePersona, assistantPersonaMode]);

  const interruptAssistant = useCallback(async () => {
    try {
      setBannerError("");
      const result = await invoke("assistant_interrupt", {});
      if (result && result.interrupted) {
        setAssistantStatus("Interrupting...");
      }
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const onToggleUsePersona = useCallback(
    async (nextValue) => {
      setUsePersona(nextValue);
      try {
        const result = await invoke("set_assistant_options", { use_persona: nextValue });
        if (result?.persona_mode) {
          setAssistantPersonaMode(String(result.persona_mode));
        }
        if (Array.isArray(result?.persona_modes) && result.persona_modes.length > 0) {
          setAssistantPersonaModes(result.persona_modes);
        }
      } catch (error) {
        setBannerError(formatError(error));
      }
    },
    [invoke]
  );

  const onSetPersonaMode = useCallback(
    async (nextMode) => {
      const target = String(nextMode || "").trim().toLowerCase() || "default";
      setAssistantPersonaMode(target);
      try {
        const result = await invoke("set_assistant_options", { persona_mode: target });
        if (result?.persona_mode) {
          setAssistantPersonaMode(String(result.persona_mode));
        }
        if (Array.isArray(result?.persona_modes) && result.persona_modes.length > 0) {
          setAssistantPersonaModes(result.persona_modes);
        }
      } catch (error) {
        setBannerError(formatError(error));
      }
    },
    [invoke]
  );

  const onSetPreferredBrowser = useCallback(
    async (nextBrowser) => {
      const target = String(nextBrowser || "").trim().toLowerCase() || "auto";
      setPreferredBrowser(target);
      try {
        const result = await invoke("set_assistant_options", { preferred_browser: target });
        if (result?.preferred_browser) {
          setPreferredBrowser(String(result.preferred_browser));
        }
      } catch (error) {
        setBannerError(formatError(error));
      }
    },
    [invoke]
  );

  const onSetChromeLlmProvider = useCallback(
    async (nextProvider) => {
      const target = String(nextProvider || "").trim().toLowerCase() || "gemini";
      setChromeLlmProvider(target);
      try {
        const result = await invoke("set_assistant_options", { chrome_llm_provider: target });
        if (result?.chrome_llm_provider) {
          setChromeLlmProvider(String(result.chrome_llm_provider));
        }
      } catch (error) {
        setBannerError(formatError(error));
      }
    },
    [invoke]
  );

  const onToggleRoutingDebug = useCallback(
    async (nextValue) => {
      setAssistantRoutingDebug(nextValue);
      try {
        await invoke("set_assistant_options", { routing_debug: nextValue });
      } catch (error) {
        setBannerError(formatError(error));
      }
    },
    [invoke]
  );

  const listAssistantProjectEntries = useCallback(
    async (path = "", kind = "all") => {
      try {
        const result = await invoke("assistant_list_project_entries", { path, kind });
        return result || { entries: [], path: "", root: "" };
      } catch (error) {
        const message = formatError(error);
        setBannerError(message);
        return { entries: [], path: "", root: "", error: message };
      }
    },
    [invoke]
  );

  const updateVoiceOptions = useCallback(
    async (nextAutoSend, nextSpeakReply) => {
      try {
        await invoke("set_voice_options", {
          auto_send: nextAutoSend,
          speak_reply: nextSpeakReply,
        });
        if (typeof nextSpeakReply === "boolean") {
          window.localStorage.setItem(VOICE_SPEAK_REPLY_STORAGE_KEY, nextSpeakReply ? "true" : "false");
        }
      } catch (error) {
        setBannerError(formatError(error));
      }
    },
    [invoke]
  );

  const onVoicePicovoiceKeyChange = useCallback((nextValue) => {
    const next = String(nextValue || "");
    setVoicePicovoiceKey(next);
    try {
      const saved = window.localStorage.getItem(VOICE_KEY_STORAGE_KEY) || "";
      setVoicePicovoiceKeySaved(Boolean(saved && saved === next));
    } catch (_error) {
      setVoicePicovoiceKeySaved(false);
    }
  }, []);

  const saveVoicePicovoiceKey = useCallback(() => {
    const cleaned = String(voicePicovoiceKey || "").trim();
    if (!cleaned) {
      setBannerError("Picovoice key is empty.");
      setVoicePicovoiceKeySaved(false);
      return;
    }
    try {
      window.localStorage.setItem(VOICE_KEY_STORAGE_KEY, cleaned);
      setVoicePicovoiceKey(cleaned);
      setVoicePicovoiceKeySaved(true);
      appendVoiceLine("system", "Picovoice key saved locally.");
    } catch (error) {
      setBannerError(`Failed to save key: ${formatError(error)}`);
      setVoicePicovoiceKeySaved(false);
    }
  }, [appendVoiceLine, voicePicovoiceKey]);

  const clearSavedVoicePicovoiceKey = useCallback(() => {
    try {
      window.localStorage.removeItem(VOICE_KEY_STORAGE_KEY);
      setVoicePicovoiceKeySaved(false);
      appendVoiceLine("system", "Saved Picovoice key removed from local storage.");
    } catch (error) {
      setBannerError(`Failed to clear saved key: ${formatError(error)}`);
    }
  }, [appendVoiceLine]);

  const startVoice = useCallback(
    async (options = {}) => {
      const resolvedAutoSend = Object.prototype.hasOwnProperty.call(options, "autoSend")
        ? Boolean(options.autoSend)
        : voiceAutoSend;
      const resolvedSpeakReply = Object.prototype.hasOwnProperty.call(options, "speakReply")
        ? Boolean(options.speakReply)
        : voiceSpeakReply;
      const resolvedOpenMic = Object.prototype.hasOwnProperty.call(options, "openMic")
        ? Boolean(options.openMic)
        : false;
      const resolvedModel = voiceModel;

      setBannerError("");
      try {
        const result = await invoke("voice_start", {
          wake_word: voiceWakeWord,
          model_size: resolvedModel,
          device_index: voiceDeviceIndex.trim() === "" ? null : voiceDeviceIndex.trim(),
          porcupine_key: voicePicovoiceKey,
          open_mic: resolvedOpenMic,
          auto_send: resolvedAutoSend,
          speak_reply: resolvedSpeakReply,
        });
        setVoiceAutoSend(resolvedAutoSend);
        setVoiceSpeakReply(resolvedSpeakReply);
        try {
          window.localStorage.setItem(VOICE_SPEAK_REPLY_STORAGE_KEY, resolvedSpeakReply ? "true" : "false");
        } catch (_error) {
          // Local storage may be unavailable in restricted environments.
        }
        setVoiceRunning(Boolean(result.started));
        setVoiceStatus(result.status || "Voice ready");
        appendVoiceLine(
          "system",
          `Voice engine started (wake word: ${result.wake_word}, model: ${result.model_size})`
        );
      } catch (error) {
        setVoiceRunning(false);
        setVoiceStatus("Voice failed to start");
        appendVoiceLine("error", `Start failed: ${formatError(error)}`);
        setBannerError(formatError(error));
      }
    },
    [appendVoiceLine, invoke, voiceAutoSend, voiceDeviceIndex, voiceModel, voicePicovoiceKey, voiceSpeakReply, voiceWakeWord]
  );

  const stopVoice = useCallback(async () => {
    setBannerError("");
    try {
      await invoke("voice_stop", {});
      setVoiceRunning(false);
      setVoiceStatus("Voice idle");
      appendVoiceLine("system", "Voice engine stopped.");
    } catch (error) {
      appendVoiceLine("error", `Stop failed: ${formatError(error)}`);
      setBannerError(formatError(error));
    }
  }, [appendVoiceLine, invoke]);

  const toggleBackgroundVoice = useCallback(
    async (enabled) => {
      const next = Boolean(enabled);
      setVoiceBackgroundEnabled(next);
      try {
        window.localStorage.setItem(VOICE_BACKGROUND_STORAGE_KEY, next ? "true" : "false");
      } catch (_error) {
        // Local storage may be unavailable in restricted environments.
      }
      if (next) {
        if (!voiceRunning) {
          await startVoice({ openMic: false });
        }
      } else if (voiceRunning) {
        await stopVoice();
      }
    },
    [startVoice, stopVoice, voiceRunning]
  );

  useEffect(() => {
    if (!voiceBackgroundEnabled) {
      backgroundVoiceInitRef.current = false;
      return;
    }
    if (!voicePicovoiceKey) {
      return;
    }
    if (voiceRunning || backgroundVoiceInitRef.current) {
      return;
    }
    backgroundVoiceInitRef.current = true;
    startVoice({ openMic: false });
  }, [startVoice, voiceBackgroundEnabled, voicePicovoiceKey, voiceRunning]);

  const toggleLiveVoiceChat = useCallback(
    async (enabled) => {
      const next = Boolean(enabled);
      setVoiceAutoSend(next);
      setVoiceSpeakReply(next);
      await updateVoiceOptions(next, next);

      if (next) {
        if (voiceRunning) {
          await stopVoice();
        }
        await startVoice({ autoSend: true, speakReply: true, openMic: true });
      } else {
        if (voiceRunning) {
          await stopVoice();
        } else {
          appendVoiceLine("system", "Live voice chat disabled.");
        }
      }
    },
    [appendVoiceLine, startVoice, stopVoice, updateVoiceOptions, voiceRunning]
  );

  const listDevices = useCallback(async () => {
    setBannerError("");
    try {
      const result = await invoke("voice_list_devices", {});
      if (!result.devices || result.devices.length === 0) {
        appendVoiceLine("error", "No input devices found.");
        return;
      }
      appendVoiceLine("system", "Available input devices:");
      for (const line of result.devices) {
        appendVoiceLine("system", line);
      }
    } catch (error) {
      appendVoiceLine("error", `Device scan failed: ${formatError(error)}`);
      setBannerError(formatError(error));
    }
  }, [appendVoiceLine, invoke]);

  const [memoryChatPrompt, setMemoryChatPrompt] = useState("");
  const [memoryChatStatus, setMemoryChatStatus] = useState("Idle");
  const [memoryChatPersona, setMemoryChatPersona] = useState("friend");
  const [memoryChatTranscript, setMemoryChatTranscript] = useState([]);
  const [memorySession, setMemorySession] = useState(null);
  const [currentQuestion, setCurrentQuestion] = useState(null);
  const [sessionMode, setSessionMode] = useState("manual"); // "manual" or "interactive"

  const executeAutomation = useCallback(
    async (method, params, actionLabel, setCardStatus) => {
      setBannerError("");
      setAutomationStatus(`${actionLabel} running...`);
      setCardStatus("Running");
      appendAutomationConsole("INFO", `${actionLabel} requested`);
      const appendDirectResult = !runtime.event_bus_running;

      try {
        const result = await invoke(method, params);
        if (result.success) {
          setCardStatus("Done");
          setAutomationStatus("Completed");
          if (appendDirectResult) {
            appendAutomationConsole("SUCCESS", `${actionLabel}: ${result.result}`);
          }
        } else {
          setCardStatus("Failed");
          setAutomationStatus("Failed");
          if (appendDirectResult) {
            appendAutomationConsole("ERROR", `${actionLabel}: ${result.result}`);
          }
        }
      } catch (error) {
        setCardStatus("Failed");
        setAutomationStatus("Failed");
        appendAutomationConsole("ERROR", `${actionLabel}: ${formatError(error)}`);
        setBannerError(formatError(error));
      }
    },
    [appendAutomationConsole, invoke, runtime.event_bus_running]
  );

  const generateAutomationCommand = useCallback(async () => {
    setBannerError("");
    const cleanPrompt = automationPrompt.trim();
    if (!cleanPrompt) {
      setBannerError("Automation request is required.");
      return;
    }
    setAutomationGenerateStatus("Generating...");
    setAutomationClarifications([]);
    try {
      const result = await invoke("automation_generate", { prompt: cleanPrompt });
      if (result.success && result.command) {
        setAutomationCommandJson(JSON.stringify(result.command, null, 2));
        setAutomationGenerateStatus(`Generated (${result.source || "local"})`);
        setAutomationClarifications([]);
        return;
      }
      const questions = Array.isArray(result.clarifications) ? result.clarifications : [];
      setAutomationClarifications(questions);
      setAutomationGenerateStatus("Needs details");
    } catch (error) {
      setAutomationGenerateStatus("Failed");
      setBannerError(formatError(error));
    }
  }, [automationPrompt, invoke]);

  const runAutomationFromPrompt = useCallback(async () => {
    setBannerError("");
    const cleanPrompt = automationPrompt.trim();
    if (!cleanPrompt) {
      setBannerError("Automation request is required.");
      return;
    }
    setAutomationGenerateStatus("Running...");
    setAutomationClarifications([]);
    setAutomationStatus("Automation running...");
    appendAutomationConsole("INFO", "Automation requested (AI)");
    const appendDirectResult = !runtime.event_bus_running;
    try {
      const result = await invoke("automation_run_prompt", { prompt: cleanPrompt });
      if (result.command) {
        setAutomationCommandJson(JSON.stringify(result.command, null, 2));
      }
      if (result.success) {
        setAutomationGenerateStatus(`Ran (${result.source || "local"})`);
        setAutomationStatus("Completed");
        if (appendDirectResult) {
          appendAutomationConsole("SUCCESS", `Automation: ${result.result}`);
        }
        return;
      }
      const questions = Array.isArray(result.clarifications) ? result.clarifications : [];
      setAutomationClarifications(questions);
      setAutomationGenerateStatus("Needs details");
      setAutomationStatus("Needs details");
      if (appendDirectResult) {
        appendAutomationConsole("ERROR", result.error || "Automation needs more detail.");
      }
    } catch (error) {
      setAutomationGenerateStatus("Failed");
      setAutomationStatus("Failed");
      appendAutomationConsole("ERROR", `Automation: ${formatError(error)}`);
      setBannerError(formatError(error));
    }
  }, [appendAutomationConsole, automationPrompt, invoke, runtime.event_bus_running]);

  const runAutomationFromPromptWithAgent = useCallback(async (agent) => {
    setBannerError("");
    const cleanPrompt = automationPrompt.trim();
    if (!cleanPrompt) {
      setBannerError("Automation request is required.");
      return;
    }
    setAutomationGenerateStatus("Running...");
    setAutomationClarifications([]);
    setAutomationStatus("Automation running...");
    appendAutomationConsole("INFO", "Automation requested (AI)");
    const appendDirectResult = !runtime.event_bus_running;
    try {
      const result = await invoke("automation_run_prompt", { prompt: cleanPrompt, agent });
      if (result.command) {
        setAutomationCommandJson(JSON.stringify(result.command, null, 2));
      }
      if (result.success) {
        setAutomationGenerateStatus(`Ran (${result.source || "local"})`);
        setAutomationStatus("Completed");
        if (appendDirectResult) {
          appendAutomationConsole("SUCCESS", `Automation: ${result.result}`);
        }
        return;
      }
      const questions = Array.isArray(result.clarifications) ? result.clarifications : [];
      setAutomationClarifications(questions);
      setAutomationGenerateStatus("Needs details");
      setAutomationStatus("Needs details");
      if (appendDirectResult) {
        appendAutomationConsole("ERROR", result.error || "Automation needs more detail.");
      }
    } catch (error) {
      setAutomationGenerateStatus("Failed");
      setAutomationStatus("Failed");
      appendAutomationConsole("ERROR", `Automation: ${formatError(error)}`);
      setBannerError(formatError(error));
    }
  }, [appendAutomationConsole, automationPrompt, invoke, runtime.event_bus_running]);

  const setAutomationPolicy = useCallback(
    async (approvalMode, riskThreshold) => {
      try {
        const params = {};
        if (approvalMode !== undefined) params.approval_mode = approvalMode;
        if (riskThreshold !== undefined) params.risk_threshold = riskThreshold;
        await invoke("set_automation_policy", params);
        appendAutomationConsole(
          "INFO",
          `Policy set: mode=${approvalMode ?? "-"} threshold=${riskThreshold ?? "-"}`
        );
      } catch (error) {
        appendAutomationConsole("ERROR", `Policy update failed: ${formatError(error)}`);
        setBannerError(formatError(error));
      }
    },
    [appendAutomationConsole, invoke]
  );

  const runCustomAutomation = useCallback(async () => {
    setBannerError("");
    const cleanJson = automationCommandJson.trim();
    if (!cleanJson) {
      setBannerError("Automation JSON is required.");
      return;
    }
    let command;
    try {
      command = JSON.parse(cleanJson);
    } catch (error) {
      setBannerError(`Invalid JSON: ${formatError(error)}`);
      return;
    }
    const label = automationCommandName.trim() || "Automation action";
    setAutomationStatus(`${label} running...`);
    appendAutomationConsole("INFO", `${label} requested`);
    const appendDirectResult = !runtime.event_bus_running;
    try {
      const result = await invoke("automation_run", {
        action_name: label,
        command,
      });
      if (result.success) {
        setAutomationStatus("Completed");
        if (appendDirectResult) {
          appendAutomationConsole("SUCCESS", `${label}: ${result.result}`);
        }
      } else {
        setAutomationStatus("Failed");
        if (appendDirectResult) {
          appendAutomationConsole("ERROR", `${label}: ${result.result}`);
        }
      }
    } catch (error) {
      setAutomationStatus("Failed");
      appendAutomationConsole("ERROR", `${label}: ${formatError(error)}`);
      setBannerError(formatError(error));
    }
  }, [appendAutomationConsole, automationCommandJson, automationCommandName, invoke, runtime.event_bus_running]);

  const runCustomAutomationWithAgent = useCallback(async (agent) => {
    setBannerError("");
    const cleanJson = automationCommandJson.trim();
    if (!cleanJson) {
      setBannerError("Automation JSON is required.");
      return;
    }
    let command;
    try {
      command = JSON.parse(cleanJson);
    } catch (error) {
      setBannerError(`Invalid JSON: ${formatError(error)}`);
      return;
    }
    const label = automationCommandName.trim() || "Automation action";
    setAutomationStatus(`${label} running...`);
    appendAutomationConsole("INFO", `${label} requested`);
    const appendDirectResult = !runtime.event_bus_running;
    try {
      const result = await invoke("automation_run", {
        action_name: label,
        command,
        agent,
      });
      if (result.success) {
        setAutomationStatus("Completed");
        if (appendDirectResult) {
          appendAutomationConsole("SUCCESS", `${label}: ${result.result}`);
        }
      } else {
        setAutomationStatus("Failed");
        if (appendDirectResult) {
          appendAutomationConsole("ERROR", `${label}: ${result.result}`);
        }
      }
    } catch (error) {
      setAutomationStatus("Failed");
      appendAutomationConsole("ERROR", `${label}: ${formatError(error)}`);
      setBannerError(formatError(error));
    }
  }, [appendAutomationConsole, automationCommandJson, automationCommandName, invoke, runtime.event_bus_running]);

  const listTasks = useCallback(async () => {
    try {
      const result = await invoke("task_list", {});
      return {
        tasks: Array.isArray(result.tasks) ? result.tasks : [],
        paused: !!result.paused,
      };
    } catch (error) {
      appendAutomationConsole("ERROR", `Task list: ${formatError(error)}`);
      return { tasks: [], paused: false };
    }
  }, [appendAutomationConsole, invoke]);

  const pauseTasks = useCallback(
    async (paused) => {
      try {
        const result = await invoke("task_pause", { paused: !!paused });
        appendAutomationConsole("INFO", `Task queue ${result.paused ? "paused" : "resumed"}.`);
        return !!result.paused;
      } catch (error) {
        appendAutomationConsole("ERROR", `Task pause: ${formatError(error)}`);
        return false;
      }
    },
    [appendAutomationConsole, invoke],
  );

  const cancelTask = useCallback(
    async (index) => {
      try {
        await invoke("task_cancel", { index });
        appendAutomationConsole("INFO", `Task #${index} canceled.`);
      } catch (error) {
        appendAutomationConsole("ERROR", `Task cancel: ${formatError(error)}`);
      }
    },
    [appendAutomationConsole, invoke],
  );

  const updateTaskPriority = useCallback(
    async (index, priority) => {
      try {
        await invoke("task_update_priority", { index, priority });
        appendAutomationConsole("INFO", `Task #${index} priority set to ${priority}.`);
      } catch (error) {
        appendAutomationConsole("ERROR", `Task priority: ${formatError(error)}`);
      }
    },
    [appendAutomationConsole, invoke],
  );

  const retryTask = useCallback(
    async (index) => {
      try {
        await invoke("task_retry", { index });
        appendAutomationConsole("INFO", `Task #${index} scheduled to retry.`);
      } catch (error) {
        appendAutomationConsole("ERROR", `Task retry: ${formatError(error)}`);
      }
    },
    [appendAutomationConsole, invoke],
  );

  const loadPersona = useCallback(async () => {
    setBannerError("");
    setPersonaStatus("Loading...");
    try {
      const result = await invoke("persona_load", { username: personaUsername });
      setTraitValues(result.values || { ...DEFAULT_PERSONA_VALUES });
      setPersonaPreview(result.instruction || composePersonaInstruction(result.values || DEFAULT_PERSONA_VALUES));
      setPersonaStatus("Loaded");
      setPersonaDirty(false);
    } catch (error) {
      setPersonaStatus("Failed");
      setBannerError(formatError(error));
    }
  }, [invoke, personaUsername]);

  const savePersona = useCallback(async () => {
    setBannerError("");
    setPersonaStatus("Saving...");
    try {
      const result = await invoke("persona_save", {
        username: personaUsername,
        values: traitValues,
      });
      setTraitValues(result.values || traitValues);
      setPersonaPreview(result.instruction || composePersonaInstruction(result.values || traitValues));
      setPersonaStatus("Saved");
      setPersonaDirty(false);
    } catch (error) {
      setPersonaStatus("Failed");
      setBannerError(formatError(error));
    }
  }, [invoke, personaUsername, traitValues]);

  const previewPersona = useCallback(async () => {
    setBannerError("");
    setPersonaStatus("Generating preview...");
    try {
      const result = await invoke("persona_preview", {
        values: traitValues,
      });
      setPersonaPreview(result.instruction || composePersonaInstruction(traitValues));
      setPersonaStatus("Preview updated");
    } catch (error) {
      setPersonaStatus("Failed");
      setBannerError(formatError(error));
    }
  }, [invoke, traitValues]);

  const resetPersona = useCallback(() => {
    const resetValues = { ...DEFAULT_PERSONA_VALUES };
    setTraitValues(resetValues);
    setPersonaPreview(composePersonaInstruction(resetValues));
    setPersonaStatus("Reset to default values");
    setPersonaDirty(true);
  }, []);

  const onTraitChange = useCallback((trait, value) => {
    const numeric = Number(value);
    setTraitValues((prev) => {
      const next = { ...prev, [trait]: numeric };
      setPersonaPreview(composePersonaInstruction(next));
      return next;
    });
    setPersonaDirty(true);
  }, []);

  const refreshLogs = useCallback(async () => {
    setBannerError("");
    setLogStatus("Loading...");
    setSelectedLogMetadata("");
    try {
      const result = await invoke("logs_refresh", { limit: Number(logLimit) });
      setLogRows(result.rows || []);
      setLogStatus(`${result.count || 0} rows`);
    } catch (error) {
      setLogStatus("Failed");
      setBannerError(formatError(error));
    }
  }, [invoke, logLimit]);

  const clearAssistantConversation = useCallback(async () => {
    setAssistantConversation([]);
    setAssistantChars(0);
    setAssistantLatency("Latency: -");
    setAssistantStatus("Idle");
    assistantRequestRef.current = null;
    activeAssistantMessageRef.current = null;
    try {
      await invoke("assistant_reset_session", {});
    } catch (_error) {
      // Keep UI responsive even if backend context clear fails.
    }
  }, [invoke]);

  const refreshAssistantMemory = useCallback(async () => {
    setBannerError("");
    setMemoryStatus("Loading...");
    try {
      if (!bridgeApi || typeof bridgeApi.invoke !== "function") {
        setMemoryRows([]);
        setMemoryPersistent(true);
        setMemoryStatus("Bridge unavailable (browser mode)");
        return;
      }
      const result = await invoke("assistant_memory_list", {
        limit: Number(memoryLimit),
        search: memorySearch.trim(),
        role: memoryRole === "all" ? null : memoryRole,
        source: memorySource === "all" ? null : memorySource,
        memory_kind: memoryKind === "all" ? null : memoryKind,
        category: memoryCategory.trim() ? memoryCategory.trim() : null,
      });
      const rows = Array.isArray(result.items) ? result.items : [];
      setMemoryRows(rows);
      setMemoryPersistent(Boolean(result.persistent ?? true));
      setMemoryStatus(`${result.count ?? rows.length} entries`);
      setSelectedMemoryEntry((prev) => {
        if (!prev) {
          return null;
        }
        if (!prev.id) {
          return null;
        }
        return rows.find((row) => row.id === prev.id) || null;
      });
    } catch (error) {
      setMemoryStatus("Failed");
      setBannerError(formatError(error));
    }
  }, [invoke, memoryCategory, memoryKind, memoryLimit, memoryRole, memorySearch, memorySource]);

  const deleteAssistantMemoryEntry = useCallback(
    async (memoryId) => {
      setBannerError("");
      try {
        const result = await invoke("assistant_memory_delete", { memory_id: memoryId });
        if (result.deleted) {
          setMemoryRows((prev) => prev.filter((row) => row.id !== memoryId));
          setSelectedMemoryEntry((prev) => (prev && prev.id === memoryId ? null : prev));
          setMemoryStatus(`Deleted entry #${memoryId}`);
        } else {
          setMemoryStatus(`Memory entry #${memoryId} was not found`);
        }
      } catch (error) {
        setMemoryStatus("Delete failed");
        setBannerError(formatError(error));
      }
    },
    [invoke]
  );

  const refreshCalendarSummary = useCallback(async () => {
    try {
      const result = await invoke("calendar_summary", {});
      setCalendarSummary(result || null);
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const listLearnedProcedures = useCallback(async () => {
    setBannerError("");
    setProcedureStatus("Loading...");
    try {
      const result = await invoke("procedure_list", {});
      const rows = Array.isArray(result.procedures) ? result.procedures : [];
      setProcedureRows(rows);
      setProcedureStatus(`${rows.length} procedures`);
    } catch (error) {
      setProcedureStatus("Failed");
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const deleteLearnedProcedure = useCallback(
    async (procedureId) => {
      setBannerError("");
      try {
        const result = await invoke("procedure_delete", { procedure_id: procedureId });
        if (result.deleted) {
          setProcedureRows((prev) => prev.filter((row) => row.id !== procedureId));
          setProcedureStatus(`Deleted procedure ${procedureId}`);
        } else {
          setProcedureStatus(`Procedure ${procedureId} was not found`);
        }
      } catch (error) {
        setProcedureStatus("Delete failed");
        setBannerError(formatError(error));
      }
    },
    [invoke]
  );

  const getProcedurePerformanceTrend = useCallback(async () => {
    setBannerError("");
    try {
      const result = await invoke("procedure_performance_trend", {});
      setPerformanceTrend(result || null);
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const onReinforceMemory = useCallback(
    async (memoryId) => {
      setBannerError("");
      // Optimistic Update
      setMemoryRows((prev) => 
        prev.map((row) => 
          row.id === memoryId 
            ? { ...row, confidence: Math.min(1.0, (row.confidence || 0.5) + 0.1), importance: Math.min(10, (row.importance || 0) + 1) } 
            : row
        )
      );
      
      try {
        const result = await invoke("assistant_memory_reinforce", { memory_id: memoryId });
        if (result.success) {
          setMemoryStatus(`Reinforced memory #${memoryId}`);
          // Final sync with backend
          await refreshAssistantMemory();
        }
      } catch (error) {
        setMemoryStatus("Reinforce failed");
        setBannerError(formatError(error));
        // Rollback on error
        await refreshAssistantMemory();
      }
    },
    [invoke, refreshAssistantMemory]
  );

  const onWeakenMemory = useCallback(
    async (memoryId) => {
      setBannerError("");
      // Optimistic Update
      setMemoryRows((prev) => 
        prev.map((row) => 
          row.id === memoryId 
            ? { ...row, confidence: Math.max(0.0, (row.confidence || 0.5) - 0.1) } 
            : row
        )
      );

      try {
        const result = await invoke("assistant_memory_weaken", { memory_id: memoryId });
        if (result.success) {
          setMemoryStatus(`Weakened memory #${memoryId}`);
          await refreshAssistantMemory();
        }
      } catch (error) {
        setMemoryStatus("Weaken failed");
        setBannerError(formatError(error));
        await refreshAssistantMemory();
      }
    },
    [invoke, refreshAssistantMemory]
  );

  const onMarkOutdated = useCallback(
    async (memoryId) => {
      setBannerError("");
      // Optimistic Update
      setMemoryRows((prev) => 
        prev.map((row) => 
          row.id === memoryId 
            ? { ...row, is_outdated: true } 
            : row
        )
      );

      try {
        const result = await invoke("assistant_memory_mark_outdated", { memory_id: memoryId });
        if (result.success) {
          setMemoryStatus(`Marked memory #${memoryId} as outdated`);
          await refreshAssistantMemory();
        }
      } catch (error) {
        setMemoryStatus("Mark outdated failed");
        setBannerError(formatError(error));
        await refreshAssistantMemory();
      }
    },
    [invoke, refreshAssistantMemory]
  );

  const onReflectMemory = useCallback(async () => {
    setBannerError("");
    setMemoryStatus("Reflecting...");
    try {
      const result = await invoke("assistant_memory_reflect", {});
      if (result.insight) {
        setMemoryInsight(result.insight);
        setMemoryStatus("Reflection complete");
        await refreshAssistantMemory(); // Refresh to see the new pattern/belief
      } else {
        setMemoryStatus("Reflection failed");
      }
    } catch (error) {
      setMemoryStatus("Reflection failed");
      setBannerError(formatError(error));
    }
  }, [invoke, refreshAssistantMemory]);

  const onGetActiveInsights = useCallback(async () => {
    setBannerError("");
    setMemoryStatus("Analyzing...");
    try {
      const result = await invoke("assistant_memory_active_insights", {});
      setActiveInsights(result);
      setMemoryStatus("Analysis complete");
    } catch (error) {
      setMemoryStatus("Analysis failed");
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const onGeneratePrediction = useCallback(async () => {
    setBannerError("");
    setMemoryStatus("Predicting...");
    try {
      const result = await invoke("assistant_memory_prediction", {});
      setPrediction(result.prediction);
      setMemoryStatus("Prediction ready");
    } catch (error) {
      setMemoryStatus("Prediction failed");
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const onUpdateUserState = useCallback(async (state) => {
    setBannerError("");
    try {
      const result = await invoke("assistant_memory_update_state", state);
      if (result.success) {
        setUserState(result.state);
      }
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const onGetInnerDialogue = useCallback(async () => {
    setBannerError("");
    setMemoryStatus("Reflecting...");
    try {
      const result = await invoke("assistant_memory_inner_dialogue", {});
      setInnerDialogue(result.dialogue);
      setMemoryStatus("Dialogue ready");
    } catch (error) {
      setMemoryStatus("Dialogue failed");
      setBannerError(formatError(error));
    }
  }, [invoke]);

  const onApplyMemoryDecay = useCallback(async () => {
    setBannerError("");
    setMemoryStatus("Cleaning up...");
    try {
      const result = await invoke("assistant_memory_decay", {});
      if (result.success) {
        setMemoryStatus(`Decayed ${result.decayed_count} entries`);
        await refreshAssistantMemory();
      }
    } catch (error) {
      setMemoryStatus("Decay failed");
      setBannerError(formatError(error));
    }
  }, [invoke, refreshAssistantMemory]);

  const clearAllAssistantMemory = useCallback(async () => {
    setBannerError("");
    setMemoryStatus("Deleting...");
    try {
      const result = await invoke("assistant_memory_clear", {});
      setMemoryRows([]);
      setSelectedMemoryEntry(null);
      setMemoryPersistent(Boolean(result.persistent ?? true));
      setMemoryStatus(`Deleted ${Number(result.deleted_count || 0)} entries`);
      setAssistantConversation([]);
      setAssistantChars(0);
      setAssistantLatency("Latency: -");
      setAssistantStatus("Idle");
      assistantRequestRef.current = null;
      activeAssistantMessageRef.current = null;
      applyOnboardingState({ completed: false, profile: DEFAULT_ONBOARDING_PROFILE }, true);
      setOnboardingStatus("Profile cleared. Please complete onboarding again.");
    } catch (error) {
      setMemoryStatus("Delete failed");
      setBannerError(formatError(error));
    }
  }, [applyOnboardingState, invoke]);

  const captureMemoryFromChat = useCallback(async () => {
    const cleanPrompt = memoryChatPrompt.trim();
    if (!cleanPrompt) {
      setBannerError("Memory capture prompt is required.");
      return;
    }
    setMemoryChatStatus("Capturing...");
    setMemoryChatTranscript((prev) => [...prev, { role: "user", text: cleanPrompt }]);
    try {
      const result = await invoke("assistant_memory_capture", {
        prompt: cleanPrompt,
        persona_role: memoryChatPersona,
      });
      if (result.saved > 0) {
        setMemoryChatStatus(`Saved ${result.saved} fact(s)`);
        setMemoryChatTranscript((prev) => [
          ...prev,
          { role: "assistant", text: `Saved ${result.saved} fact(s)` },
        ]);
        await refreshAssistantMemory();
      } else {
        const err = result.error || "No facts extracted.";
        setMemoryChatStatus("Failed");
        setMemoryChatTranscript((prev) => [...prev, { role: "assistant", text: err }]);
        setBannerError(err);
      }
      setMemoryChatPrompt("");
    } catch (error) {
      const message = formatError(error);
      setMemoryChatStatus("Failed");
      setMemoryChatTranscript((prev) => [...prev, { role: "assistant", text: message }]);
      setBannerError(message);
    }
  }, [invoke, memoryChatPersona, memoryChatPrompt, refreshAssistantMemory]);

  const startMemorySession = useCallback(async () => {
    setBannerError("");
    setMemoryChatStatus("Starting session...");
    try {
      const result = await invoke("assistant_memory_session_start", {
        persona_role: memoryChatPersona,
      });
      
      if (result.status === "active" && result.questions) {
        setMemorySession(result);
        setCurrentQuestion(result.questions[0]);
        setSessionMode("interactive");
        setMemoryChatTranscript((prev) => [
          ...prev,
          { role: "assistant", text: `I'll ask you some questions to get to know you better as your ${result.persona}. Let's start!` },
          { role: "assistant", text: result.questions[0].question }
        ]);
        setMemoryChatStatus(`Question 1 of ${result.questions.length}`);
      } else {
        setMemoryChatStatus("Failed to start session");
        setBannerError(result.error || "Failed to start memory session");
      }
    } catch (error) {
      const message = formatError(error);
      setMemoryChatStatus("Failed");
      setBannerError(message);
    }
  }, [invoke, memoryChatPersona]);

  const continueMemorySession = useCallback(async () => {
    const answer = memoryChatPrompt.trim();
    if (!answer) {
      setBannerError("Please answer the question");
      return;
    }
    if (!memorySession || !currentQuestion) {
      setBannerError("No active memory session");
      return;
    }

    setMemoryChatStatus("Processing...");
    setMemoryChatTranscript((prev) => [...prev, { role: "user", text: answer }]);
    
    try {
      const result = await invoke("assistant_memory_session_continue", {
        session_id: memorySession.session_id,
        answer: answer,
        current_question: memorySession.current_question,
        persona_role: memorySession.persona,
      });
      
      if (result.status === "active" && result.next_question) {
        setCurrentQuestion(result.next_question);
        setMemorySession(prev => ({ ...prev, current_question: result.current_question }));
        setMemoryChatTranscript((prev) => [
          ...prev,
          { role: "assistant", text: `✓ Saved: ${result.saved_facts.join(", ")}` },
          { role: "assistant", text: result.next_question.question }
        ]);
        setMemoryChatPrompt("");
        setMemoryChatStatus(`Question ${result.current_question + 1} - Keep going!`);
        
        // Refresh memory display
        await refreshAssistantMemory();
      } else {
        // Session ended or error
        setMemoryChatStatus("Session ended");
        setMemoryChatTranscript((prev) => [
          ...prev,
          { role: "assistant", text: "Great! I've learned so much about you. Feel free to start a new session anytime!" }
        ]);
        setSessionMode("manual");
        setMemorySession(null);
        setCurrentQuestion(null);
      }
    } catch (error) {
      const message = formatError(error);
      setMemoryChatStatus("Failed");
      setMemoryChatTranscript((prev) => [...prev, { role: "assistant", text: message }]);
      setBannerError(message);
    }
  }, [invoke, memoryChatPrompt, memorySession, currentQuestion, refreshAssistantMemory]);

  const endMemorySession = useCallback(async () => {
    if (!memorySession) return;
    
    try {
      await invoke("assistant_memory_session_end", {
        session_id: memorySession.session_id,
      });
      
      setMemoryChatTranscript((prev) => [
        ...prev,
        { role: "assistant", text: "Session ended. Thanks for sharing!" }
      ]);
      setSessionMode("manual");
      setMemorySession(null);
      setCurrentQuestion(null);
      setMemoryChatStatus("Session ended");
    } catch (error) {
      setBannerError(formatError(error));
    }
  }, [invoke, memorySession]);

  useEffect(() => {
    const previous = previousDomainRef.current;
    previousDomainRef.current = activeDomain;
    if (activeDomain === "memory" && previous !== "memory") {
      refreshAssistantMemory();
    }
    if (activeDomain === "overview" && previous !== "overview") {
      refreshCalendarSummary();
    }
    if (activeDomain === "procedures" && previous !== "procedures") {
      listLearnedProcedures();
      getProcedurePerformanceTrend();
    }
  }, [activeDomain, refreshAssistantMemory, refreshCalendarSummary, listLearnedProcedures, getProcedurePerformanceTrend]);

  // The orbital core is the home screen and reads "next up" from the calendar,
  // so fetch it once on mount too. The domain-switch effect above can't cover
  // this: previousDomainRef starts at "overview", so entering the app already
  // on overview never satisfies its `previous !== "overview"` guard.
  useEffect(() => {
    refreshCalendarSummary();
  }, [refreshCalendarSummary]);

  return {
    navEntries,
    activeDomain,
    setActiveDomain,
    startupError,
    bannerError,
    runtime,
    domains: {
      overview: {
        health,
        runtime,
        activity,
        onboarding: {
          completed: onboardingCompleted,
          persistent: onboardingPersistent,
          profile: onboardingProfile,
        },
        onEditOnboarding: openOnboarding,
        onRunHealthCheck: runHealthCheck,
        onStartEventBus: startEventBus,
        onStopEventBus: stopEventBus,
        onOpenExternal: openExternal,
        calendarSummary,
        onGetCalendarSummary: refreshCalendarSummary,
      },
      procedures: {
        procedureRows,
        procedureStatus,
        performanceTrend,
        onListLearnedProcedures: listLearnedProcedures,
        onDeleteLearnedProcedure: deleteLearnedProcedure,
        onGetProcedurePerformanceTrend: getProcedurePerformanceTrend,
      },
      assistant: {
        prompt,
        setPrompt,
        usePersona,
        onToggleUsePersona,
        personaMode: assistantPersonaMode,
        personaModes: assistantPersonaModes,
        onSetPersonaMode,
        preferredBrowser,
        onSetPreferredBrowser,
        chromeLlmProvider,
        onSetChromeLlmProvider,
        routingDebug: assistantRoutingDebug,
        onToggleRoutingDebug,
        onListProjectEntries: listAssistantProjectEntries,
        onPickLocalPath: pickLocalPath,
        onOpenWidget: openWidget,
        onCloseWidget: closeWidget,
        onShowMainWindow: showMainWindow,
        liveVoiceChat: voiceAutoSend && voiceSpeakReply,
        onToggleLiveVoiceChat: toggleLiveVoiceChat,
        assistantStatus,
        assistantLatency,
        assistantBusy,
        assistantChars,
        conversation: assistantConversation,
        onSendPrompt: sendPrompt,
        onInterrupt: interruptAssistant,
        onClearConversation: clearAssistantConversation,
        voice: {
          wakeWord: voiceWakeWord,
          setWakeWord: setVoiceWakeWord,
          model: voiceModel,
          setModel: setVoiceModel,
          deviceIndex: voiceDeviceIndex,
          setDeviceIndex: setVoiceDeviceIndex,
          picovoiceKey: voicePicovoiceKey,
          setPicovoiceKey: onVoicePicovoiceKeyChange,
          picovoiceKeySaved: voicePicovoiceKeySaved,
          onSavePicovoiceKey: saveVoicePicovoiceKey,
          onClearSavedPicovoiceKey: clearSavedVoicePicovoiceKey,
          showKey: voiceShowKey,
          setShowKey: setVoiceShowKey,
          autoSend: voiceAutoSend,
          setAutoSend: setVoiceAutoSend,
          backgroundEnabled: voiceBackgroundEnabled,
          onToggleBackground: toggleBackgroundVoice,
          speakReply: voiceSpeakReply,
          setSpeakReply: setVoiceSpeakReply,
          running: voiceRunning,
          status: voiceStatus,
          pendingCount: voicePendingCount,
          transcript: voiceTranscript,
          onUpdateOptions: updateVoiceOptions,
          onStart: startVoice,
          onStop: stopVoice,
          onListDevices: listDevices,
        },
      },
      automation: {
        appName,
        setAppName,
        pageUrl,
        setPageUrl,
        searchQuery,
        setSearchQuery,
        autoOpenStatus,
        autoPageStatus,
        autoSearchStatus,
        automationStatus,
        automationConsole,
        automationPrompt,
        setAutomationPrompt,
        automationCommandJson,
        setAutomationCommandJson,
        automationCommandName,
        setAutomationCommandName,
        automationGenerateStatus,
        automationClarifications,
        onGenerateAutomationCommand: generateAutomationCommand,
        onRunAutomationFromPrompt: runAutomationFromPrompt,
        onRunAutomationFromPromptWithAgent: runAutomationFromPromptWithAgent,
        onRunCustomAutomation: runCustomAutomation,
        onRunCustomAutomationWithAgent: runCustomAutomationWithAgent,
        onSetAutomationPolicyAllow: () => setAutomationPolicy("allow"),
        onSetAutomationPolicyPermissive: () => setAutomationPolicy(undefined, 0.7),
        onExecuteOpenApp: () =>
          executeAutomation("automation_open_app", { application: appName }, "Open application", setAutoOpenStatus),
        onExecuteOpenPage: () =>
          executeAutomation("automation_open_page", { url: pageUrl }, "Open page", setAutoPageStatus),
        onExecuteSearch: () =>
          executeAutomation("automation_search", { query: searchQuery }, "Search web", setAutoSearchStatus),
        onExecuteOpenAppWithAgent: (agent) =>
          executeAutomation("automation_open_app", { application: appName, agent }, "Open application", setAutoOpenStatus),
        onExecuteOpenPageWithAgent: (agent) =>
          executeAutomation("automation_open_page", { url: pageUrl, agent }, "Open page", setAutoPageStatus),
        onExecuteSearchWithAgent: (agent) =>
          executeAutomation("automation_search", { query: searchQuery, agent }, "Search web", setAutoSearchStatus),
        onListAgents: async () => {
          const result = await invoke("agent_list", {});
          return Array.isArray(result.agents) ? result.agents : [];
        },
        onSaveAgent: async (agent) => {
          const result = await invoke("agent_save", { agent });
          return result;
        },
        onDeleteAgent: async (agent_id) => {
          const result = await invoke("agent_delete", { agent_id });
          return result;
        },
        onReorderAgents: async (order_ids) => {
          const ids = Array.isArray(order_ids) ? order_ids : [];
          const result = await invoke("agent_reorder", { order_ids: ids });
          return result;
        },
        onRunAgent: async (agent_id, promptText, allowedTools = undefined, planActions = undefined) => {
          const params = { agent_id, prompt: promptText };
          if (Array.isArray(allowedTools) && allowedTools.length > 0) {
            params.allowed_tools = allowedTools;
          }
          if (Array.isArray(planActions) && planActions.length > 0) {
            params.plan_actions = planActions;
          }
          const result = await invoke("agent_run", params);
          return result;
        },
        onCancelAgentRun: async (run_id) => {
          const result = await invoke("agent_run_cancel", { run_id });
          return result;
        },
        onPreviewAgentPlan: async (agent_id, promptText) => {
          const result = await invoke("agent_plan", { agent_id, prompt: promptText });
          return result;
        },
        onEnqueueAgentTask: async (agent_id, promptText, priority = 5, maxRetries = 1, runAt = undefined, repeatIntervalSec = undefined) => {
          const payload = { agent_id, prompt: promptText, priority, max_retries: maxRetries };
          if (typeof runAt === "number" && isFinite(runAt) && runAt > 0) payload.run_at = runAt;
          if (typeof repeatIntervalSec === "number" && isFinite(repeatIntervalSec) && repeatIntervalSec > 0) payload.repeat_interval_sec = repeatIntervalSec;
          const result = await invoke("agent_enqueue", payload);
          return result;
        },
        onRunCoordinatorPipeline: async (coordinator_id, agent_ids, goalText) => {
          const result = await invoke("agent_run_pipeline", { coordinator_id, agent_ids, goal: goalText });
          return result;
        },
        onRunAgentGraph: async (coordinator_id, graph_data, goalText) => {
          const result = await invoke("agent_run_graph", { coordinator_id, graph_data, goal: goalText });
          return result;
        },
        onGenerateAgentWorkflow: async (goalText) => {
          const result = await invoke("agent_generate_workflow", { goal: goalText });
          return result;
        },
        onListTasks: listTasks,
        onPauseTasks: pauseTasks,
        onCancelTask: cancelTask,
        onUpdateTaskPriority: updateTaskPriority,
        onRetryTask: retryTask,
      },
      eventBus: {
        eventType,
        setEventType,
        eventPayloadText,
        setEventPayloadText,
        eventAutoscroll,
        setEventAutoscroll,
        eventMonitorLines,
      eventMonitorEntries,
        runtime,
        monitorRef,
        onStartEventBus: startEventBus,
        onPublishEvent: publishEvent,
        onClearEventMonitor: clearEventMonitor,
      },
      persona: {
        traitGroups: TRAIT_GROUPS,
        personaUsername,
        setPersonaUsername,
        personaStatus,
        personaDirty,
        traitValues,
        personaPreview,
        onLoadPersona: loadPersona,
        onSavePersona: savePersona,
        onPreviewPersona: previewPersona,
        onResetPersona: resetPersona,
        onTraitChange,
      },
      logs: {
        logLimit,
        setLogLimit,
        logStatus,
        logRows,
        selectedLogMetadata,
        onRefreshLogs: refreshLogs,
        onSelectMetadata: setSelectedLogMetadata,
      },
      memory: {
        memoryLimit,
        setMemoryLimit,
        memorySearch,
        setMemorySearch,
        memoryRole,
        setMemoryRole,
        memorySource,
        setMemorySource,
        memoryKind,
        setMemoryKind,
        memoryCategory,
        setMemoryCategory,
        memoryStatus,
        memoryPersistent,
        memoryRows,
        memoryInsight,
        activeInsights,
        prediction,
        userState,
        innerDialogue,
        memoryIntensity,
        setMemoryIntensity,
        selectedMemoryEntry,
        onSelectMemoryEntry: setSelectedMemoryEntry,
        onRefreshMemory: refreshAssistantMemory,
        onDeleteMemoryEntry: deleteAssistantMemoryEntry,
        onClearAllMemory: clearAllAssistantMemory,
        onReinforceMemory: onReinforceMemory,
        onWeakenMemory: onWeakenMemory,
        onMarkOutdated: onMarkOutdated,
        onReflectMemory: onReflectMemory,
        onGetActiveInsights: onGetActiveInsights,
        onGeneratePrediction: onGeneratePrediction,
        onUpdateUserState: onUpdateUserState,
        onGetInnerDialogue: onGetInnerDialogue,
        onApplyMemoryDecay: onApplyMemoryDecay,
        chatPrompt: memoryChatPrompt,
        setChatPrompt: setMemoryChatPrompt,
        chatStatus: memoryChatStatus,
        chatTranscript: memoryChatTranscript,
        chatPersona: memoryChatPersona,
        setChatPersona: setMemoryChatPersona,
        onCaptureChat: captureMemoryFromChat,
        sessionMode,
        memorySession,
        currentQuestion,
        onStartMemorySession: startMemorySession,
        onContinueMemorySession: continueMemorySession,
        onEndMemorySession: endMemorySession,
      },
    },
    onboarding: {
      open: onboardingOpen,
      completed: onboardingCompleted,
      persistent: onboardingPersistent,
      busy: onboardingBusy,
      status: onboardingStatus,
      profile: onboardingProfile,
      onSave: saveOnboarding,
      onOpen: openOnboarding,
      onClose: closeOnboarding,
    },
  };
}

export default useSecretaryConsole;
