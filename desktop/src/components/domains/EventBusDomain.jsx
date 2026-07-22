import DomainHeader from "./DomainHeader.jsx";

function EventBusDomain({
  eventType,
  setEventType,
  eventPayloadText,
  setEventPayloadText,
  eventAutoscroll,
  setEventAutoscroll,
  eventMonitorLines,
  runtime,
  monitorRef,
  onStartEventBus,
  onPublishEvent,
  onClearEventMonitor,
}) {
  return (
    <div className="domain domain-animate" style={{ flex: 1, minHeight: 0, overflow: "hidden", display: "flex", flexDirection: "column" }}>
      <DomainHeader title="Event Bus" subtitle="Publish and monitor structured flow" />

      <section className="section">
        <div className="section-title">Publisher</div>
        <div className="event-publisher">
          <input value={eventType} onChange={(event) => setEventType(event.target.value)} placeholder="Event type" />
          <textarea
            value={eventPayloadText}
            rows={6}
            onChange={(event) => setEventPayloadText(event.target.value)}
            placeholder='{"payload": "..."}'
          />
          <div className="event-actions">
            <button type="button" className="ghost-btn" onClick={onStartEventBus}>
              Start Bus
            </button>
            <button type="button" className="primary" onClick={onPublishEvent}>
              Publish
            </button>
          </div>
        </div>
      </section>

      <section className="section grow" style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column" }}>
        <div className="section-title">Stream</div>
        <div className="event-stream-head">
          <button
            type="button"
            className={eventAutoscroll ? "pill-btn active" : "pill-btn"}
            onClick={() => setEventAutoscroll(!eventAutoscroll)}
          >
            Autoscroll {eventAutoscroll ? "On" : "Off"}
          </button>
          <span className="mono">Events {runtime.event_count}</span>
          <button type="button" className="ghost-btn" onClick={onClearEventMonitor}>
            Clear
          </button>
        </div>
        <div ref={monitorRef} className="log-stream mono" style={{ flex: 1, minHeight: 0, overflowY: "auto" }}>
          {eventMonitorLines.map((line, idx) => (
            <div key={`${idx}_${line}`} className="log-line">
              {line}
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

export default EventBusDomain;
