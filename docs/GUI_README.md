# Secretary Control Panel GUI (Legacy Tkinter)

Note: The primary desktop GUI is now Electron + React (`desktop/`). This document describes the legacy Tkinter interface.

This project now includes a desktop GUI to operate your local secretary from one place.

Module:
- `app/gui/secretary_control_panel.py`

Launch command:

```bash
source .venv/bin/activate
python -m app.gui.secretary_control_panel
```

## What The GUI Covers

The operator console is organized into six domains via a left navigation rail:

1. `Overview`
- Runs full bedrock health checks (`LLM`, `PostgreSQL`, `Qdrant`).
- Starts/stops the event bus.
- Shows runtime metrics (`queue depth`, `last event`) and a styled activity timeline.

2. `Assistant`
- Sends prompts directly to the local LLM.
- Optional persona prompt injection from `PersonaManager`.
- Streams responses into the UI with status and latency feedback.
- Includes DragonEar voice interaction:
  - Wake-word listening
  - Animated listening waveform
  - Live transcript panel
  - Optional auto-send transcript to assistant
  - Optional spoken replies (`say` on macOS)
  - Whisper model selector (default `large-v3` for highest accuracy)

3. `Automation`
- Action cards for opening apps, opening pages, and running search.
- Uses `ActionDispatcher` so existing safety approval prompts still apply.
- Writes output to a terminal-style execution console.

4. `Event Bus`
- Publishes custom events with JSON payloads.
- Auto-starts event bus if needed.
- Includes event counter, auto-scroll toggle, and realtime event monitor.

5. `Persona Engine`
- Loads and saves psychographic trait values.
- Groups sliders into personality + behavioral modifier sections.
- Live preview of generated system instruction as sliders move.

6. `Logs`
- Pulls recent logs from PostgreSQL.
- Displays level/message/time in a table.
- Shows level-colored rows and structured metadata for selected rows.

## Runtime Behavior

- Long tasks run in background threads (health checks, LLM calls, DB reads).
- UI updates are marshaled back to the main thread via an internal queue.
- On window close:
  - Event bus is stopped gracefully.
  - Browser automation context is closed if it was opened.

## Prerequisites

1. Python environment

```bash
source .venv/bin/activate
```

2. Backing services should be reachable (typically via Docker):
- Ollama
- PostgreSQL
- Qdrant

Bring services up:

```bash
docker compose up -d
```

Default local endpoints used by the GUI when env vars are not set:
- `OLLAMA_BASE_URL=http://localhost:11434`
- `POSTGRES_HOST=localhost` and `POSTGRES_PORT=5432`
- `QDRANT_HOST=localhost` and `QDRANT_PORT=6333`

If you run the GUI inside a container network instead, set env vars to service DNS names (for example `postgres`, `qdrant`, `ollama`).
If you run Docker Ollama alongside local Ollama, map Docker to port `11435` and set `OLLAMA_FALLBACK_BASE_URL=http://localhost:11435`.

3. macOS permissions (if using automation/perception):
- Accessibility permissions for terminal/Python process.
- Microphone permissions for audio features.
- A valid Picovoice access key for wake-word detection (enter it in the Voice card).

## Common Troubleshooting

1. `LLM FAILED` on health check
- Verify Ollama container is running.
- Confirm `OLLAMA_BASE_URL` and `OLLAMA_MODEL_NAME` environment values.

2. `PostgreSQL FAILED` or empty log tab
- Verify DB container is running and credentials match env vars.
- Confirm `DATABASE_URL` is valid if set manually.

3. `Qdrant FAILED`
- Ensure Qdrant service is up on expected host/port.

4. Automation runs but does nothing
- Approve requested actions in the safety popup dialog.
- Verify application name exists on your OS (for open app actions).

5. Voice mode does not start
- Paste a valid Picovoice access key into the Voice card (`Picovoice Key` field).
- Optional: set `PORCUPINE_KEY` in your shell or `.env` to prefill the GUI field.
- Confirm microphone permission is granted to Terminal/Python.
- In GUI, use **List Devices** and set the correct input `Device Index` if needed.
- Use a lighter Whisper model (`base.en` or `small.en`) if startup is slow.

## Notes

- The GUI does not replace your backend architecture; it orchestrates existing modules.
- Existing event handlers in `app/core/event_bus.py` are reused as-is.
