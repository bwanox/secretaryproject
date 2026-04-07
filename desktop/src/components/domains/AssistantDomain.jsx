import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";

function AssistantDomain({
  prompt,
  setPrompt,
  assistantBusy,
  conversation,
  personaMode,
  personaModes,
  onSetPersonaMode,
  onSendPrompt,
  onInterrupt,
  onClearConversation,
  onListProjectEntries,
  onPickLocalPath,
  compact = false,
}) {
  const threadRef = useRef(null);
  const inputRef = useRef(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerMode, setPickerMode] = useState("file");
  const [pickerEntries, setPickerEntries] = useState([]);
  const [pickerPath, setPickerPath] = useState("");
  const [pickerQuery, setPickerQuery] = useState("");
  const [pickerLoading, setPickerLoading] = useState(false);
  const [pickerError, setPickerError] = useState("");
  const availablePersonaModes = Array.isArray(personaModes) && personaModes.length > 0
    ? personaModes
    : [{ id: "default", label: "Default", description: "Balanced assistant behavior." }];
  const activePersonaMode = availablePersonaModes.find((mode) => mode.id === personaMode) || availablePersonaModes[0];

  // Auto-scroll to bottom
  useEffect(() => {
    if (threadRef.current) {
      threadRef.current.scrollTop = threadRef.current.scrollHeight;
    }
  }, [conversation, assistantBusy]);

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      onSendPrompt();
    }
  };

  const loadEntries = async (nextPath = "") => {
    if (typeof onListProjectEntries !== "function") {
      setPickerError("Project browser unavailable.");
      return;
    }
    setPickerLoading(true);
    setPickerError("");
    const result = await onListProjectEntries(nextPath || "", "all");
    const entries = Array.isArray(result?.entries) ? result.entries : [];
    setPickerEntries(entries);
    setPickerPath(result?.path || "");
    if (result?.error) {
      setPickerError(String(result.error));
    }
    setPickerLoading(false);
  };

  const appendAttachmentToken = (token) => {
    if (!token) return;
    setPrompt((previousPrompt) => {
      const before = previousPrompt.endsWith(" ") || previousPrompt.length === 0 ? "" : " ";
      return `${previousPrompt}${before}${token}`;
    });
  };

  const openNativePicker = async (kind) => {
    if (typeof onPickLocalPath !== "function") {
      return false;
    }
    try {
      const result = await onPickLocalPath(kind);
      const selectedPath = String(result?.path || "").trim();
      if (!result?.canceled && selectedPath) {
        appendAttachmentToken(kind === "directory" ? `@files(${selectedPath})` : `@file(${selectedPath})`);
        closePicker();
      }
      return true;
    } catch (_error) {
      return false;
    }
  };

  const startAttachmentFlow = async (kind) => {
    setPickerMode(kind === "directory" ? "dir" : "file");
    setPickerQuery("");
    const openedNative = await openNativePicker(kind);
    if (!openedNative) {
      setPickerOpen(true);
    }
  };

  const closePicker = () => {
    setPickerOpen(false);
    setPickerQuery("");
    setPickerError("");
  };

  useEffect(() => {
    if (pickerOpen) {
      loadEntries(pickerPath);
    }
  }, [pickerOpen]);

  const visibleEntries = pickerEntries.filter((entry) => {
    if (!entry || !entry.name) return false;
    if (pickerMode === "dir" && !entry.is_dir) return false;
    if (!pickerQuery) return true;
    return entry.name.toLowerCase().includes(pickerQuery.toLowerCase());
  });
  const parentPath = pickerPath ? pickerPath.split("/").slice(0, -1).join("/") : "";

  const formatTimestamp = (raw) => {
    if (!raw) return "-";
    const d = new Date(raw);
    if (!Number.isNaN(d.getTime())) {
      return d.toLocaleTimeString([], { hour12: false });
    }
    const text = String(raw);
    const parts = text.split(" ");
    const last = parts[parts.length - 1] || "";
    if (/^\d{2}:\d{2}:\d{2}$/.test(last)) {
      return last;
    }
    return text;
  };

  const executionBadge = (message) => {
    if (!message || message.role !== "assistant" || !message.execution?.label) {
      return null;
    }
    const kind = String(message.execution.kind || "").trim().toLowerCase() || "local";
    const titleParts = [
      message.execution.label,
      message.execution.provider,
      message.execution.model,
      message.execution.detail,
    ].filter(Boolean);
    return (
      <span
        className={`message-execution execution-${kind}`}
        title={titleParts.join(" | ")}
      >
        {message.execution.label}
      </span>
    );
  };

  return (
    <div className="mind-container">
      <div className="chat-log" ref={threadRef}>
        {conversation.map((msg) => (
          <div key={msg.id} className="chat-message">
            <div className="message-header">
              <span className="timestamp">[{formatTimestamp(msg.timestamp)}]</span>
              <span className={`message-speaker ${msg.role === 'user' ? 'user' : ''}`}>
                {msg.role === 'user' ? 'USER' : 'SECRETARY'}
              </span>
              {executionBadge(msg)}
              <div className="header-line"></div>
            </div>
              {msg.cloud_text && (
                <details className="cloud-reasoning-draft" style={{ marginBottom: '10px', fontSize: '0.85em', color: 'var(--slate)' }}>
                  <summary style={{ cursor: 'pointer', fontStyle: 'italic', opacity: 0.8 }}>
                    {msg.status === 'streaming' && !msg.text ? "Abstracting details & Thinking in Cloud..." : "Cloud Reasoning (Abstracted)"}
                  </summary>
                  <div style={{ padding: '8px', marginTop: '4px', background: 'var(--graphite)', borderRadius: '4px', borderLeft: '2px solid var(--amber)' }}>
                    <ReactMarkdown remarkPlugins={[remarkGfm, remarkBreaks]}>
                      {msg.cloud_text}
                    </ReactMarkdown>
                  </div>
                </details>
              )}
              {msg.text && (
                <ReactMarkdown 
                  remarkPlugins={[remarkGfm, remarkBreaks]}
                  components={{
                    code({node, inline, className, children, ...props}) {
                      return !inline ? (
                        <pre className="code-block" style={{ backgroundColor: 'var(--graphite)', padding: '10px', borderRadius: '0' }}>
                          <code className={className} {...props}>
                            {children}
                          </code>
                        </pre>
                      ) : (
                        <code className="inline-code" style={{ backgroundColor: 'var(--graphite)', padding: '2px 4px' }} {...props}>
                          {children}
                        </code>
                      )
                    }
                  }}
                >
                  {msg.text}
                </ReactMarkdown>
              )}
          </div>
        ))}
        {assistantBusy && (
          <div className="streaming-cursor" style={{ color: 'var(--amber)', animation: 'pulse 1s infinite' }}>
            ▌
          </div>
        )}
      </div>

      <div className="chat-input-area">
        <div className="input-row">
          <span className="prompt-marker">&gt;</span>
          <textarea
            ref={inputRef}
            className="chat-input"
            value={prompt}
            onChange={(event) => setPrompt(event.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Type command..."
            rows={1}
            style={{ resize: 'none', height: '24px' }}
          />
        </div>
        <div className="quick-actions">
          <span className="action-bracket" onClick={onClearConversation}>[CLEAR]</span>
          {assistantBusy && <span className="action-bracket" onClick={onInterrupt} style={{ color: 'var(--red-err)' }}>[STOP]</span>}
          <span className="action-bracket" onClick={() => setPrompt("Plan my day")}>[PLAN]</span>
          <span className="action-bracket" onClick={() => setPrompt("Summarize memory")}>[MEMORY]</span>
          <span
            className="action-bracket"
            onClick={() => startAttachmentFlow("file")}
          >
            [ATTACH FILE]
          </span>
          <span
            className="action-bracket"
            onClick={() => startAttachmentFlow("directory")}
          >
            [ATTACH DIR]
          </span>
        </div>
        <div className="assistant-mode-bar">
          <span className="assistant-mode-label">MODE</span>
          <select
            className="assistant-mode-select"
            value={personaMode || "default"}
            onChange={(event) => onSetPersonaMode(event.target.value)}
          >
            {availablePersonaModes.map((mode) => (
              <option key={mode.id} value={mode.id}>{mode.label}</option>
            ))}
          </select>
          <span className="assistant-mode-description">{activePersonaMode?.description || ""}</span>
        </div>

        {pickerOpen && (
          <div className="assistant-file-picker">
            <div className="assistant-file-picker-header">
              <div className="assistant-file-picker-modes">
                <button
                  type="button"
                  className={pickerMode === "file" ? "ghost-btn active" : "ghost-btn"}
                  onClick={() => setPickerMode("file")}
                >
                  File
                </button>
                <button
                  type="button"
                  className={pickerMode === "dir" ? "ghost-btn active" : "ghost-btn"}
                  onClick={() => setPickerMode("dir")}
                >
                  Directory
                </button>
              </div>
              <input
                className="ghost-input"
                value={pickerQuery}
                onChange={(event) => setPickerQuery(event.target.value)}
                placeholder="Filter..."
              />
              <button type="button" className="ghost-btn" onClick={closePicker}>
                Close
              </button>
            </div>
            <div className="assistant-file-picker-path mono">
              {pickerPath ? `/${pickerPath}` : "/"}
            </div>
            <div className="assistant-file-picker-list">
              {pickerLoading && <div className="assistant-file-picker-empty">Loading…</div>}
              {pickerError && !pickerLoading && (
                <div className="assistant-file-picker-empty">{pickerError}</div>
              )}
              {!pickerLoading && !pickerError && pickerPath && (
                <button
                  type="button"
                  className="assistant-file-picker-item dir"
                  onClick={() => loadEntries(parentPath)}
                >
                  <span>..</span>
                </button>
              )}
              {!pickerLoading && !pickerError && visibleEntries.length === 0 && (
                <div className="assistant-file-picker-empty">
                  {pickerQuery ? "No matches." : "No files in this folder."}
                </div>
              )}
              {!pickerLoading &&
                !pickerError &&
                visibleEntries.map((entry) => (
                  <button
                    key={entry.path}
                    type="button"
                    className={`assistant-file-picker-item ${entry.is_dir ? "dir" : "file"}`}
                    onClick={() => {
                      if (entry.is_dir) {
                        if (pickerMode === "dir") {
                          appendAttachmentToken(`@files(${entry.path})`);
                          closePicker();
                        } else {
                          loadEntries(entry.path);
                        }
                      } else {
                        appendAttachmentToken(`@file(${entry.path})`);
                        closePicker();
                      }
                    }}
                  >
                    <span>{entry.name}</span>
                    <span className="mono">{entry.is_dir ? "dir" : "file"}</span>
                  </button>
                ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export default AssistantDomain;
