# Electron GUI Migration Guide

This project now includes an Electron + React operator console that replaces the Tkinter GUI.

## Paths

- Electron main process: `desktop/electron/main.cjs`
- Electron preload bridge: `desktop/electron/preload.cjs`
- React app: `desktop/src/App.jsx`
- Python sidecar bridge: `app/gui/secretary_bridge.py`
- Python service layer: `app/gui/secretary_service.py`

## Feature Mapping (Tkinter -> Electron)

1. Overview
- Bedrock health check (`LLM`, `PostgreSQL`, `Qdrant`)
- Event bus start/stop
- Runtime metrics (`queue depth`, `last event`, `event count`)
- Activity timeline

2. Assistant
- Prompt entry and response generation through `OllamaClient`
- Persona instruction toggle
- Streamed response chunks (bridge events)
- Latency and reply char count

3. Dragonic Voice Control
- Start/stop DragonEar
- Wake word / model / device / Picovoice key inputs
- Auto-send transcript + optional spoken replies
- Live transcript feed and queued transcript count
- List input devices

4. Automation
- Open app
- Open URL
- Google search
- Console-style execution feed

5. Event Bus
- Publish custom event type + JSON payload
- Live event monitor
- Auto-scroll and clear monitor

6. Persona Engine
- Load/save persona by username
- Sliders for Big Five + behavior modifiers
- Preview generated system instruction

7. Logs
- Refresh by row limit
- Table view (time, level, message)
- Metadata inspector

## Run

```bash
source .venv/bin/activate
cd desktop
npm install
npm run dev
```

## Notes

- Electron main process starts Python bridge as a child process (`python -m app.gui.secretary_bridge`).
- Renderer never talks to Python directly; all calls go through IPC (`window.secretaryApi.invoke`).
- Bridge emits server-side events (assistant chunks, event bus events, voice transcripts, activity updates) back to renderer.
