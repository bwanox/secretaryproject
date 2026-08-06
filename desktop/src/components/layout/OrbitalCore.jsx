import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

/**
 * The assistant rendered as the centre of the room rather than a panel in a
 * dashboard: a live canvas core, its domains hanging overhead as a canopy of
 * beads, service health reading as vitals on the rim, and activity rising
 * through the field and dissolving.
 *
 * Two modes share one core so navigating never feels like a page swap:
 *   core   — centred, full field (this replaces the old Overview domain)
 *   domain — parked at the left edge with the canopy docked beside it
 */

const REDUCED = typeof window !== "undefined" && window.matchMedia
  ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
  : false;

/* Angles (degrees, 0 = east, clockwise on screen) placing the canopy as an arc
   that runs up over the top and back down, deliberately leaving the lower
   ~150° clear for telemetry, the command seam and the field controls.
   "overview" never appears here — the core itself is the way home — which is
   what keeps the count at 8 and every position on the arc. */
const CANOPY_ANGLES = [200, 226, 252, 278, 304, 330, 356, 22];

/* Vitals hug the rim down the left flank. Kept well away from vertical: at
   radii this large an angle near 90° lands directly on the command seam. */
const VITAL_ANGLES = [140, 158, 176, 194];

/* Radial layering, in multiples of the core radius. The canopy has to clear
   the field's vertical bounds — at 1.72 the canopy circle was as tall as the
   field itself and the topmost label sat off-screen. */
const RIM_R = 1.18;
const CANOPY_R = 1.5;

function drawOrb(ctx, geom, rings, motes, t) {
  const { w, h, cx, cy, R } = geom;
  ctx.clearRect(0, 0, w, h);

  const bloom = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.5);
  bloom.addColorStop(0, "rgba(206,236,255,0.30)");
  bloom.addColorStop(0.34, "rgba(140,190,235,0.10)");
  bloom.addColorStop(1, "rgba(10,20,32,0)");
  ctx.fillStyle = bloom;
  ctx.beginPath();
  ctx.arc(cx, cy, R * 1.5, 0, Math.PI * 2);
  ctx.fill();

  const nucleus = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 0.4);
  nucleus.addColorStop(0, "rgba(244,252,255,0.55)");
  nucleus.addColorStop(1, "rgba(190,225,255,0)");
  ctx.fillStyle = nucleus;
  ctx.beginPath();
  ctx.arc(cx, cy, R * 0.4, 0, Math.PI * 2);
  ctx.fill();

  rings.forEach((ring) => {
    const rot = ring.tilt + (REDUCED ? 0 : t * ring.speed);
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(rot);
    ctx.scale(1, ring.squash);
    const r = R * ring.scale;
    const grad = ctx.createLinearGradient(-r, 0, r, 0);
    grad.addColorStop(0, "rgba(190,228,255,0)");
    grad.addColorStop(0.5, `rgba(226,244,255,${ring.alpha})`);
    grad.addColorStop(1, "rgba(190,228,255,0)");
    ctx.strokeStyle = grad;
    ctx.lineWidth = 1.15 / ring.squash;
    ctx.beginPath();
    ctx.arc(0, 0, r, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  });

  motes.forEach((m) => {
    const a = m.a + (REDUCED ? 0 : t * m.speed);
    const r = R * m.scale;
    const x = Math.cos(a) * r;
    const y = Math.sin(a) * r * m.squash;
    const px = cx + Math.cos(m.tilt) * x - Math.sin(m.tilt) * y;
    const py = cy + Math.sin(m.tilt) * x + Math.cos(m.tilt) * y;
    ctx.fillStyle = "rgba(238,250,255,0.85)";
    ctx.beginPath();
    ctx.arc(px, py, m.size, 0, Math.PI * 2);
    ctx.fill();
  });

  ctx.strokeStyle = "rgba(170,212,245,0.16)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.arc(cx, cy, R * 1.18, 0, Math.PI * 2);
  ctx.stroke();
}

function OrbitalCore({
  mode = "core",
  navEntries = [],
  activeDomain,
  onSelectDomain,
  health = {},
  runtime = {},
  activity = [],
  calendarSummary,
  assistant = {},
  onOpenExternal,
  onRunHealthCheck,
  onStartEventBus,
  onStopEventBus,
  onEditOnboarding,
}) {
  const wrapRef = useRef(null);
  const canvasRef = useRef(null);
  const geomRef = useRef({ w: 0, h: 0, cx: 0, cy: 0, R: 0 });
  const [geom, setGeom] = useState({ cx: 0, cy: 0, R: 0 });

  const isCore = mode === "core";

  /* --- generative core ---------------------------------------------------- */
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const ctx = canvas.getContext("2d");
    if (!ctx) return undefined;

    const rings = Array.from({ length: 5 }, (_, i) => ({
      scale: 0.42 + i * 0.15,
      squash: 0.24 + i * 0.13,
      tilt: (i * 37 * Math.PI) / 180,
      speed: (i % 2 ? -1 : 1) * (0.055 + i * 0.022),
      alpha: (0.5 - i * 0.06).toFixed(3),
    }));

    const motes = Array.from({ length: 16 }, () => ({
      scale: 0.5 + Math.random() * 0.72,
      a: Math.random() * Math.PI * 2,
      speed: (Math.random() > 0.5 ? 1 : -1) * (0.13 + Math.random() * 0.3),
      squash: 0.2 + Math.random() * 0.6,
      tilt: Math.random() * Math.PI,
      size: 0.7 + Math.random() * 1.5,
    }));

    let raf = 0;
    const start = performance.now();

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const next = {
        w: rect.width,
        h: rect.height,
        cx: rect.width / 2,
        cy: rect.height / 2,
        R: Math.min(rect.width, rect.height) * 0.29,
      };
      geomRef.current = next;
      setGeom({ cx: next.cx, cy: next.cy, R: next.R });
    };

    resize();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(resize) : null;
    if (observer) observer.observe(canvas);
    window.addEventListener("resize", resize);

    const frame = (now) => {
      drawOrb(ctx, geomRef.current, rings, motes, (now - start) / 1000);
      if (!REDUCED) raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);

    return () => {
      cancelAnimationFrame(raf);
      if (observer) observer.disconnect();
      window.removeEventListener("resize", resize);
    };
  }, []);

  /* Recompute geometry when the core parks or re-centres. */
  useLayoutEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const next = {
      w: rect.width,
      h: rect.height,
      cx: rect.width / 2,
      cy: rect.height / 2,
      R: Math.min(rect.width, rect.height) * 0.29,
    };
    geomRef.current = next;
    setGeom({ cx: next.cx, cy: next.cy, R: next.R });
  }, [mode]);

  /* --- derived readouts --------------------------------------------------- */
  const vitals = [
    { label: `Queue ${runtime?.queue_depth ?? 0}`, state: (runtime?.queue_depth ?? 0) > 0 ? "warn" : "ok" },
    { label: "LLM", state: health?.LLM ? "ok" : "bad" },
    { label: "Postgres", state: health?.PostgreSQL ? "ok" : "bad" },
    { label: "Qdrant", state: health?.Qdrant ? "ok" : "bad" },
  ].map((v, i) => ({ ...v, angle: VITAL_ANGLES[i] }));

  const needsSetup = !health?.LLM || !health?.PostgreSQL || !health?.Qdrant;
  const busy = Boolean(assistant?.assistantBusy);
  const word = busy ? "Working" : "Listening";

  const nextUp = calendarSummary?.next;
  const subLines = [];
  if (nextUp?.title) {
    subLines.push(
      <React.Fragment key="next">
        Next · <b>{nextUp.title}</b>
        {nextUp.start_time ? ` — ${nextUp.start_time}` : ""}
        <br />
      </React.Fragment>
    );
  }
  subLines.push(
    <React.Fragment key="counts">
      {runtime?.event_count ?? 0} events · {runtime?.last_event || "idle"}
    </React.Fragment>
  );

  const telemetry = (Array.isArray(activity) ? activity : []).slice(-3).reverse();

  /* The seam writes straight into the assistant's own prompt state rather than
     a local draft: sendPrompt() takes no argument and reads that state, so a
     local copy would submit a stale value on the first Enter. */
  const submit = useCallback(() => {
    if (!String(assistant?.prompt || "").trim()) return;
    if (typeof assistant?.onSendPrompt === "function") assistant.onSendPrompt();
    if (activeDomain !== "assistant" && typeof onSelectDomain === "function") {
      onSelectDomain("assistant");
    }
  }, [assistant, activeDomain, onSelectDomain]);

  /* --- canopy ------------------------------------------------------------- */
  const entries = (Array.isArray(navEntries) ? navEntries : []).filter(
    (e) => Array.isArray(e) && e[0] && e[0] !== "overview"
  );

  const canopy = entries.map(([id, label], i) => {
    const angle = CANOPY_ANGLES[i] ?? 200 + (i * 360) / Math.max(entries.length, 1);
    return (
      <button
        key={id}
        type="button"
        className={`node${activeDomain === id ? " on" : ""}`}
        onClick={() => onSelectDomain?.(id)}
        style={
          isCore
            ? {
                left: `${geom.cx + Math.cos((angle * Math.PI) / 180) * geom.R * CANOPY_R}px`,
                top: `${geom.cy + Math.sin((angle * Math.PI) / 180) * geom.R * CANOPY_R}px`,
              }
            : undefined
        }
      >
        <span className="bead" />
        <span className="name">{label}</span>
      </button>
    );
  });

  return (
    <div className="orbital" ref={wrapRef}>
      <canvas className="orb-canvas" ref={canvasRef} />

      {/* The core is the way home, which is why "overview" is not a canopy
          node. In domain mode it's the only way back. */}
      {!isCore && (
        <button
          type="button"
          className="core-home"
          onClick={() => onSelectDomain?.("overview")}
          title="Back to the core"
        >
          Core
        </button>
      )}

      {isCore ? (
        <>
          {/* Positions derive from measured canvas geometry, so hold the
              radial layers back until the first measure lands — otherwise
              every bead paints at the origin for a frame. */}
          <div className="orb-layer" style={{ opacity: geom.R > 0 ? 1 : 0 }}>
            {canopy}
          </div>

          <div className="orb-layer" style={{ opacity: geom.R > 0 ? 1 : 0 }}>
            {vitals.map((v) => (
              <div
                key={v.label}
                className={`vital${v.state === "warn" ? " is-warn" : v.state === "bad" ? " is-bad" : ""}`}
                style={{
                  left: `${geom.cx + Math.cos((v.angle * Math.PI) / 180) * geom.R * RIM_R}px`,
                  top: `${geom.cy + Math.sin((v.angle * Math.PI) / 180) * geom.R * RIM_R}px`,
                }}
              >
                <i />
                {v.label}
              </div>
            ))}
          </div>

          <div className="core-read">
            <div className="word">{word}</div>
            <div className="sub">{subLines}</div>
          </div>

          {telemetry.length > 0 && (
            <div className="telemetry">
              {telemetry.map((entry, i) => (
                <span key={`${entry.timestamp}_${i}`}>{entry.message}</span>
              ))}
            </div>
          )}

          {needsSetup && (
            <div className="core-setup">
              <span>
                {!health?.LLM ? "Ollama offline" : "Data services offline"} — core running degraded
              </span>
              <button
                type="button"
                className="quiet"
                onClick={() =>
                  onOpenExternal?.(
                    !health?.LLM
                      ? "https://ollama.com/download"
                      : "https://www.docker.com/products/docker-desktop/"
                  )
                }
              >
                Fix
              </button>
            </div>
          )}

          {/* Field controls. These were the only home for health-check,
              event-bus-stop and profile editing before the Overview panel
              became the core, so they live here now rather than disappearing. */}
          <div className="field-acts">
            <button type="button" className="quiet" onClick={onRunHealthCheck}>
              Health check
            </button>
            {runtime?.event_bus_running ? (
              <button type="button" className="quiet" onClick={onStopEventBus}>
                Stop bus
              </button>
            ) : (
              <button type="button" className="quiet" onClick={onStartEventBus}>
                Start bus
              </button>
            )}
            <button type="button" className="quiet" onClick={onEditOnboarding}>
              Profile
            </button>
          </div>

          <div className="cmd-seam">
            <div className="row">
              <span className="caret">›</span>
              <input
                value={assistant?.prompt ?? ""}
                onChange={(e) => assistant?.setPrompt?.(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") submit();
                }}
                placeholder="Speak, or type a task"
                aria-label="Command input"
              />
            </div>
            <div className="seam" />
            <div className="hint">{busy ? "Working" : "Wake word active"}</div>
          </div>
        </>
      ) : (
        <div className="canopy-docked">{canopy}</div>
      )}
    </div>
  );
}

export default OrbitalCore;
