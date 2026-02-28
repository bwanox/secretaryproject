

# Cognitive Secretary — Operator Console (Design System v2)

This document defines the **premium interaction and visual direction** for:

```
app/gui/secretary_control_panel.py
```

This is no longer just a control panel.

It is a **real-time Cognitive Operations Interface**.

---

# 1. Product Positioning

The Secretary GUI is a:

> High-clarity operational cockpit for monitoring, steering, and shaping an AI cognitive stack in real time.

Design goals:

* Make system state emotionally obvious
* Reduce cognitive load under pressure
* Make interaction feel deliberate and controlled
* Introduce subtle motion and feedback for trust
* Feel “calm intelligence”, not dev-tool chaos

---

# 2. Visual Design Language (Premium Upgrade)

## 2.1 Visual Mood

Instead of beige-paper console:

We shift toward:

* **Soft dark mode default**
* Low-glare surfaces
* Intentional contrast hierarchy
* Controlled accent usage
* Minimal noise

Emotion:

> Quiet power.
> Like a Bloomberg terminal meets a Mac system panel.

---

## 2.2 Layout Structure

### Window

* Title: `Cognitive Secretary — Operator Console`
* Default size: `1360x880`
* Min size: `1200x780`

### Layout Composition

```
[ Top Command Bar ]
-------------------------------------
[ Left Navigation Rail ] [ Workspace ]
```

Instead of default Notebook tabs, upgrade to:

* Vertical navigation rail
* Icons + labels
* Active indicator bar (accent strip)
* Smooth highlight on selection

Feels more modern than traditional tab strips.

---

# 3. Design Tokens (Updated System)

Replace warm paper palette with refined cool-neutral system:

```python
self.palette = {
    "bg_primary": "#0F172A",        # deep slate
    "bg_surface": "#111827",        # panel background
    "bg_elevated": "#1E293B",       # cards
    "border": "#243041",
    "text_primary": "#E5E7EB",
    "text_secondary": "#94A3B8",
    "accent": "#14B8A6",
    "accent_soft": "#0D9488",
    "success": "#10B981",
    "warning": "#F59E0B",
    "danger": "#EF4444",
    "log_bg": "#0B1220"
}
```

Rules:

* Accent only for interaction + active state
* Status colors never used decoratively
* Text contrast always ≥ accessible

---

# 4. Typography Upgrade

Replace generic global font usage with hierarchy:

* App title: `Avenir Next Demi Bold 16`
* Section headers: `Avenir Next Demi Bold 13`
* Body: `Avenir Next 11`
* Micro labels: `Avenir Next 10`
* Logs: `Menlo 10`

Hierarchy matters:

* 3 visual sizes max per panel
* Reduce bold overuse
* Use spacing instead of separators

---

# 5. Interaction System (Major Upgrade)

## 5.1 Global Status Pill (Redesigned)

Instead of static badge:

Make it:

* Rounded pill
* Slight padding
* Dynamic glow
* Animated pulse while running

States:

| State   | Color          | Behavior              |
| ------- | -------------- | --------------------- |
| Idle    | text_secondary | static                |
| Running | warning        | subtle pulse          |
| Healthy | success        | fade-in               |
| Error   | danger         | short shake animation |

Psychological effect:
You *feel* the system state.

---

## 5.2 Micro-Interactions

Add:

* Hover state for buttons (accent_soft background)
* Press state (slight inset effect)
* Disabled state (opacity 0.5)
* Animated streaming cursor in Assistant tab
* Fade-in log entries

Even in Tkinter, you can simulate:

* background color transitions
* timed text insertion effects
* soft state toggles

---

# 6. Information Architecture (Refined)

Replace flat tabs with structured “Operational Domains”.

Left Navigation Rail:

1. Overview
2. Assistant
3. Automation
4. Event Bus
5. Persona Engine
6. Logs

Each domain uses:

* Header block
* Content cards
* Clear grouping
* Consistent spacing (24px vertical rhythm)

---

# 7. Domain Redesign

---

## 7.1 Overview (Former Dashboard)

Now structured into 3 card blocks:

### 1. System Health Card

Each service:

```
● LLM
● PostgreSQL
● Qdrant
```

Left colored dot:

* Green = connected
* Yellow = degraded
* Red = unavailable

Avoid text like “OK”.
Use visual signals.

---

### 2. Runtime Metrics Card

Display:

* Event Bus Status
* Queue Depth
* Last Event
* Throughput (optional future)

Make metrics big and centered.
Numbers should feel important.

---

### 3. Activity Timeline

Instead of simple text area:

Style entries:

```
[12:03:45]  USER_SPOKE
[12:03:46]  LLM_REPLIED
[12:04:02]  ACTION_EXECUTED
```

* Timestamp muted
* Event type accent colored
* Errors red
* Use vertical spacing between entries

Feels structured instead of log-dump.

---

## 7.2 Assistant (Upgraded UX)

Enhancements:

* Separate Prompt Input Card
* Output Streaming Card
* “Send” primary accent button
* Loading indicator next to button
* Optional typing animation indicator

When streaming:

* Append chunk
* Keep scroll pinned
* Show blinking caret

Optional:
Add response latency metric displayed after completion.

---

## 7.3 Automation

Reframe as:

> Action Execution Center

Use card grid for quick actions:

[ Open App ]
[ Open Web ]
[ Google Search ]

Each action card:

* Title
* Short description
* Execute button
* Inline status result

Result console below styled as terminal:

* log_bg background
* mono font
* colored prefixes:

  * INFO
  * ERROR
  * SUCCESS

---

## 7.4 Event Bus

Upgrade from dev console to structured inspector.

Split layout:

Left:

* Event Type Dropdown
* JSON Payload Editor
* Publish Button

Right:

* Event Stream Monitor

Add:

* Auto-scroll toggle
* Clear button
* Event counter
* Highlight newly arrived events for 1 second

Feels like devtools, not plain text.

---

## 7.5 Persona Engine (Major UX Win)

Instead of flat sliders:

Group traits:

### Personality (Big Five)

* Openness
* Conscientiousness
* Extraversion
* Agreeableness
* Neuroticism

### Behavioral Modifiers

* Verbosity
* Tone
* Risk Tolerance

Add:

* Live preview refresh on slider move
* Reset to default button
* Subtle “unsaved changes” indicator
* Preview card styled like Assistant system block

This makes persona tuning feel like shaping an intelligence, not tweaking numbers.

---

## 7.6 Logs (Professional Upgrade)

Replace simple table look with:

* Clean table styling
* Hover highlight row
* Level-based coloring:

  * INFO muted
  * WARNING amber
  * ERROR red

Right side:

* Metadata inspector panel
* Pretty-printed JSON
* Collapsible view (future enhancement)

Feels like a production log viewer.

---

# 8. Motion & Feedback System

Even in Tkinter:

Simulate:

* Fade-in via timed color transition
* Pulse effect using after()
* Soft slide illusions by padding animation
* Animated streaming text

Never overuse motion.
Only where it improves clarity.

---

# 9. Technical Interaction Model (Unchanged Core, Better UX)

Architecture remains:

* Background threads via `_run_async`
* `ui_queue` marshaling
* 75ms poll interval

But add:

* UI state machine:

  * idle
  * running
  * error
* Centralized `set_status(state, message)`

Avoid scattered label updates.

---

# 10. Premium UX Principles Applied

✔ Clear visual hierarchy
✔ Calm dark environment
✔ Reduced visual clutter
✔ Controlled accent usage
✔ Motion communicates state
✔ Structured cards over flat layouts
✔ Emotional feedback via color + micro animation

---

# 11. Future UX Enhancements (Optional)

* Command palette (⌘K style search)
* Global keyboard shortcuts
* Collapsible navigation rail
* Theme toggle (light/dark)
* Real-time performance graph
* Dockable panels

---

# 12. Run

```bash
source .venv/bin/activate
python -m app.gui.secretary_control_panel
```


