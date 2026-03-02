# Secretary Project

A powerful, local-first AI executive assistant that lives on your desktop. The Secretary Project combines a modern Electron GUI, voice interaction, and intelligent desktop automation to help manage your digital life.

## 🚀 Quick Start for New Users

### Option 1: Clone and Run (Recommended)

1. **Clone the repository**
   ```bash
   git clone <your-repo-url>
   cd secretaryproject
   ```

2. **Start infrastructure services**
   ```bash
   docker compose up -d
   ```

3. **Configure Ollama endpoint**
   ```bash
   cp .env.example .env

   # If you use the Ollama service from docker compose (host port 11435)
   # edit .env and set:
   # OLLAMA_BASE_URL=http://localhost:11435
   ```
   If you run Ollama directly on your machine, use `http://localhost:11434` instead.

4. **Setup Python environment**
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

5. **Setup and run the GUI**
   ```bash
   cd desktop
   npm install
   npm run dev
   ```

### Option 2: Docker-First Approach

If you prefer containerized infrastructure:

1. **Clone and start full stack**
   ```bash
   git clone <your-repo-url>
   cd secretaryproject
   docker compose up -d
   ```

2. **Access the app**
   - Ollama (compose): `http://localhost:11435`
   - Qdrant: `http://localhost:6333`
   - PostgreSQL: `localhost:5432`
   - Electron GUI: Run `cd desktop && npm run dev` for the desktop interface
   - Note: the current `docker-compose.yaml` does not expose a standalone Python HTTP API on `:8000`.

## 📋 Prerequisites

### System Requirements
- **Python**: 3.10 or higher
- **Node.js**: 18+ (for the GUI)
- **Docker**: For running database services
- **Ollama**: Either local (`http://localhost:11434`) or via Docker Compose (`http://localhost:11435`)
- **OS**: macOS (primary support), Linux/Windows (partial support)

### macOS Permissions (Required for automation/perception)
- **Accessibility permissions**: For terminal/Python process to control mouse/keyboard
- **Microphone permissions**: For voice features
- **Screen recording permissions**: For computer vision features

### Linux Permissions
- **X11 display access**: For desktop automation
- **PulseAudio**: For voice features
- **Wayland support**: Partial (XWayland required)

### Windows Permissions
- **Administrator rights**: For some automation features
- **Windows Defender exclusions**: May be needed for automation

## 🔧 Configuration Reference

### Environment Variables

#### Core Settings
```bash
# LLM Configuration
ASSISTANT_LLM_PROVIDER=ollama          # ollama, gemini
OLLAMA_BASE_URL=http://localhost:11434  # local Ollama; use http://localhost:11435 for compose Ollama
ASSISTANT_LLM_CLOUD=gemini              # Cloud fallback provider

# Database Configuration  
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_USER=ai_user
POSTGRES_PASSWORD=ai_password
POSTGRES_DB=ai_db

# Vector Store Configuration
QDRANT_HOST=localhost
QDRANT_PORT=6333
```

#### Voice Settings
```bash
# Picovoice Configuration
PORCUPINE_KEY=your_access_key_here
VOICE_WAKE_SENSITIVITY=0.35           # 0.1 to 1.0

# TTS Configuration
SECRETARY_TTS_BACKEND=auto              # auto, coqui, system, none
SECRETARY_TTS_COQUI_MODEL=tts_models/en/vctk/vits
SECRETARY_TTS_COQUI_CLI=              # Path to coqui TTS CLI
SECRETARY_TTS_COQUI_SPEAKER=          # Speaker ID for multi-speaker models
SECRETARY_TTS_COQUI_LANGUAGE=         # Optional language override
```

#### Automation & Vision Settings
```bash
# Desktop Automation
SECRETARY_VISION_ENABLED=false          # Enable AI vision (default: false for reliability)
OLLAMA_VISION_MODEL=llava               # Vision model used for AI screen targeting
SECRETARY_VISION_MAX_DIM=1024           # Max image dimension for vision
SECRETARY_VISION_JPEG_QUALITY=65        # JPEG compression quality
SECRETARY_VISION_MIN_CONF=0.25          # Minimum confidence threshold

# YOLO Configuration
SECRETARY_YOLO_ENABLED=true             # Enable YOLO object detection
SECRETARY_YOLO_MODEL=yolov8n.pt         # YOLO model file
SECRETARY_YOLO_DEVICE=                  # Device: cuda, cpu, or empty for auto
SECRETARY_YOLO_CONF=0.25                # Confidence threshold
SECRETARY_YOLO_MAX_BOXES=20             # Maximum detection boxes

# Color Detection
SECRETARY_CORNER_COLOR_MIN_SCORE=55     # Minimum color match score

# Smart Fallback System
SMART_FALLBACK_ENABLED=true             # Enable intelligent fallback for failed actions
```

#### Memory & Context Settings
```bash
# Memory Configuration
ASSISTANT_MEMORY_USER=default
ASSISTANT_MEMORY_SUMMARY_INTERVAL=8
ASSISTANT_MEMORY_SUMMARY_MAX_CHARS=900
ASSISTANT_SEMANTIC_MEMORY_ENABLED=true

# 3-Lane Memory System
OLLAMA_EMBED_MODEL=nomic-embed-text     # Embedding model (nomic-embed-text, mxbai-embed-large, all-minilm)
OLLAMA_EMBED_SIZE=768                   # Embedding dimension (must match model)
MEMORY_RAW_RETENTION_HOURS=168          # Raw lane retention (default: 7 days)
MEMORY_BUDGET_IDENTITY=2                # Max identity/profile memories to retrieve
MEMORY_BUDGET_FACTS=3                   # Max task-relevant facts to retrieve
MEMORY_BUDGET_CONVERSATION=1            # Max recent conversation snippets
MEMORY_BUDGET_MAX_CHARS=2000            # Max total characters for memory context

# Context Window
ASSISTANT_CONTEXT_WINDOW=32             # Chat history window
ASSISTANT_MEMORY_SNIPPET_LIMIT=6        # Memory snippets to include
ASSISTANT_FILE_CONTEXT_MAX_FILES=4       # Maximum files in context
ASSISTANT_FILE_CONTEXT_MAX_CHARS=6000    # Maximum characters in context
```

#### TTS Settings
```bash
# Text-to-Speech (environment variables)
SECRETARY_TTS_BACKEND=auto              # auto, coqui, system, none
SECRETARY_TTS_COQUI_MODEL=tts_models/en/vctk/vits
SECRETARY_TTS_COQUI_CLI=
SECRETARY_TTS_COQUI_SPEAKER=
SECRETARY_TTS_COQUI_LANGUAGE=
```

### .env File Example
Create a `.env` file from the tracked template:

```bash
cp .env.example .env
```

Then adjust values for your environment (especially Ollama endpoint and voice key):

```bash
# Core Configuration
ASSISTANT_LLM_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11435

# Database
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_USER=ai_user
POSTGRES_PASSWORD=ai_password
POSTGRES_DB=ai_db

# Vector Store
QDRANT_HOST=localhost
QDRANT_PORT=6333

# Voice (Required for wake word)
PORCUPINE_KEY=your_access_key_here

# Automation (Reliability-focused)
SECRETARY_VISION_ENABLED=false
OLLAMA_VISION_MODEL=llava
SECRETARY_YOLO_ENABLED=true

# For AI-first "open first video/result" clicking:
# SECRETARY_VISION_ENABLED=true
# SECRETARY_VISION_MIN_CONF=0.25

# Memory
ASSISTANT_MEMORY_USER=default
```

## 📁 Project Structure

```
secretaryproject/
├── app/                          # Python backend
│   ├── automation/               # Desktop automation modules
│   │   ├── desktop.py           # Desktop control (mouse, keyboard, vision)
│   │   ├── browser.py           # Browser automation
│   │   ├── dispatcher.py        # Action dispatcher
│   │   └── telemetry.py         # Usage tracking
│   ├── gui/                     # GUI backend
│   │   ├── secretary_service.py # Main service layer
│   │   ├── secretary_bridge.py  # Electron bridge
│   │   └── routing/            # Intent routing
│   │       ├── classifier.py    # LLM intent classification
│   │       ├── decision_engine.py # Route decisions
│   │       └── capability_engine.py # Capability scoring
│   ├── perception/              # Audio and visual perception
│   │   ├── audio.py             # Audio processing (DragonEar)
│   │   ├── screen.py            # Screen capture and analysis
│   │   └── manager.py           # Perception coordination
│   ├── persona/                 # Personality engine
│   │   ├── engine.py            # Persona management
│   │   ├── models.py            # Personality models
│   │   └── behavior_loop.py     # Behavior generation
│   ├── memory/                  # 3-Lane Memory System
│   │   ├── models.py            # Memory data models
│   │   ├── embeddings.py        # Ollama embedding provider
│   │   ├── lanes.py             # Raw/Fact/Summary lane managers
│   │   ├── retrieval.py         # Budgeted memory retrieval
│   │   └── summarizer.py        # Session/daily summarization
│   ├── episodic/                # Episode tracking
│   │   ├── manager.py           # Episode management
│   ├── privacy/                 # Privacy and security
│   │   ├── identity_store.py    # Identity management
│   │   ├── sensitivity.py       # Data sensitivity analysis
│   │   └── placeholder.py       # Data placeholder system
│   ├── core/                    # Core utilities
│   │   └── event_bus.py         # Event system
│   ├── llm_client.py            # LLM client abstraction
│   ├── memory_manager.py        # Legacy memory management
│   └── vector_store.py          # Vector store interface
├── desktop/                     # Electron + React GUI
│   ├── electron/               # Electron main process
│   │   ├── main.cjs            # Main process entry
│   │   └── preload.cjs         # Preload script
│   ├── src/                    # React frontend
│   │   ├── components/         # UI components
│   │   ├── hooks/              # React hooks
│   │   ├── utils/              # Utility functions
│   │   └── App.jsx             # Main React app
│   ├── package.json            # Node.js dependencies
│   └── vite.config.js          # Vite configuration
├── db/                          # Database schemas
│   └── init.sql                # PostgreSQL initialization
├── docs/                        # Documentation
│   ├── ELECTRON_GUI_README.md  # Electron GUI migration guide
│   ├── GUI_README.md           # Legacy Tkinter GUI docs
│   └── generate_report.py      # Report generation
├── tests/                       # Test files
│   └── stress_test.py          # Performance testing
├── docker-compose.yaml         # Infrastructure services
├── requirements.txt            # Python dependencies
├── .gitignore                  # Git ignore rules
└── LICENSE                     # MIT License
```

## 🎯 Features Deep Dive

### 🖥️ Modern GUI (Electron + React)

The Secretary Project features a sophisticated desktop interface built with Electron and React:

**Architecture:**
- **Main Process**: Manages application lifecycle, window management, and Python bridge
- **Renderer Process**: React-based UI with real-time updates
- **Bridge Communication**: Secure IPC between Python backend and Electron frontend

**Key Components:**
- **Overview Domain**: System health monitoring, event bus control, activity timeline
- **Assistant Domain**: Direct LLM interaction with streaming responses
- **Voice Domain**: DragonEar integration with wake word detection
- **Automation Domain**: Action cards for desktop and browser automation
- **Event Bus Domain**: Real-time event monitoring and publishing
- **Persona Domain**: Psychographic trait configuration with live preview
- **Logs Domain**: PostgreSQL log viewer with metadata inspection

**Development Commands:**
```bash
cd desktop
npm run dev        # Development mode
npm run build      # Production build
npm run dist       # Package for distribution
```

### 🧠 Intelligence & Memory System

**Local LLM Integration:**
- **Primary**: Ollama with models like Llama 3, Mistral, CodeLlama
- **Fallback**: Google Gemini for cloud processing
- **Context Management**: Configurable window sizes and memory integration

**3-Lane Memory Architecture:**

The memory system uses a three-lane architecture for efficient context management:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           MEMORY SYSTEM FLOW                                │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  User Input ──┬──────────────────────────────────────────────────────────┐  │
│               │                                                          │  │
│               ▼                                                          │  │
│  ┌─────────────────────┐                                                 │  │
│  │     RAW LANE        │  Immutable chat events                          │  │
│  │  (7-day retention)  │  • Session-grouped                              │  │
│  │                     │  • Source tracking                              │  │
│  └──────────┬──────────┘                                                 │  │
│             │                                                            │  │
│             │ Summarization Triggers:                                    │  │
│             │ • Session end / Inactivity (30 min)                        │  │
│             │ • Daily digest (3 AM)                                      │  │
│             ▼                                                            │  │
│  ┌─────────────────────┐    ┌─────────────────────┐                      │  │
│  │    FACT LANE        │    │   SUMMARY LANE      │                      │  │
│  │   (Persistent)      │    │   (Persistent)      │                      │  │
│  │                     │    │                     │                      │  │
│  │ • confidence: 0-1   │    │ • Session summaries │                      │  │
│  │ • last_seen         │    │ • Daily digests     │                      │  │
│  │ • source_refs[]     │    │ • Profile summary   │                      │  │
│  │ • expires_at        │    │                     │                      │  │
│  │ • categories[]      │    │                     │                      │  │
│  └──────────┬──────────┘    └──────────┬──────────┘                      │  │
│             │                          │                                 │  │
│             └────────────┬─────────────┘                                 │  │
│                          │                                               │  │
│                          ▼                                               │  │
│             ┌─────────────────────────────┐                              │  │
│             │    BUDGETED RETRIEVER       │                              │  │
│             │                             │                              │  │
│             │  Budget Allocation:         │                              │  │
│             │  • 1-2 identity/profile     │                              │  │
│             │  • 2-3 task-relevant facts  │                              │  │
│             │  • 1 recent conversation    │                              │  │
│             │  • Max 2000 chars total     │                              │  │
│             └──────────────┬──────────────┘                              │  │
│                            │                                             │  │
│                            ▼                                             │  │
│             ┌─────────────────────────────┐                              │  │
│             │      LLM CONTEXT            │◄─────────────────────────────┘  │
│             │   (System Prompt)           │                                 │
│             └─────────────────────────────┘                                 │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

| Lane | Purpose | Retention | Key Features |
|------|---------|-----------|--------------|
| **Raw** | Chat events | Short (7 days default) | Immutable, session-grouped, source tracking |
| **Fact** | Canonical facts | Persistent | Confidence scores, expiry dates, source refs |
| **Summary** | Condensed context | Persistent | Session/daily/profile summaries |

**Lane Details:**

- **Raw Lane**: Stores immutable chat events with short retention. Automatically cleaned up after summarization.
- **Fact Lane**: Stores canonical facts with:
  - `confidence`: 0.0-1.0 reliability score (boosted on reconfirmation)
  - `last_seen`: Timestamp of last reference
  - `source_refs`: List of raw memory IDs that contributed
  - `expires_at`: Optional expiration for time-sensitive facts
  - `categories`: Semantic categories (identity, preferences, goals, work, etc.)
- **Summary Lane**: Stores three types of summaries:
  - Session summaries (triggered on session end or inactivity)
  - Daily digests (scheduled daily consolidation)
  - Profile summaries (rolling user profile from identity facts)

**Summarization Triggers:**
- Session end (explicit or inactivity-based)
- Topic shift / inactivity window (configurable, default 30 min)
- Daily scheduled digest (configurable hour, default 3 AM)

**Budgeted Retrieval Policy:**

Memory retrieval follows a strict budget to keep context concise:

```
1-2 identity/profile memories (who is the user)
2-3 task/context-relevant facts (relevant to current query)
1   recent conversational snippet (continuity)
```

Configure via environment variables:
```bash
MEMORY_BUDGET_IDENTITY=2
MEMORY_BUDGET_FACTS=3
MEMORY_BUDGET_CONVERSATION=1
MEMORY_BUDGET_MAX_CHARS=2000
```

**Ollama Embeddings:**

The memory system uses real vector embeddings via Ollama (with hash-based fallback):

```bash
# Configure embedding model
OLLAMA_EMBED_MODEL=nomic-embed-text  # Default, 768 dimensions
# Alternatives: mxbai-embed-large (1024d), all-minilm (384d)
```

**Usage Example:**
```python
from app.memory import MemorySystem

# Initialize
memory = MemorySystem(user_key="user123")

# Record chat messages (automatically session-grouped)
memory.record_message(role="user", content="My name is Alice")
memory.record_message(role="assistant", content="Nice to meet you, Alice!")

# Add explicit facts
memory.add_fact(
    content="User prefers dark mode",
    categories=["preferences"],
    importance=5,
)

# Retrieve context for LLM prompt
context = memory.get_context_for_prompt(
    query="What theme should I use?",
    system_instructions="You are a helpful assistant.",
)
# Returns: { system_context, history, memory_context }

# End session (triggers summarization)
memory.end_session()
```

**Episodic Memory:**
- **Vector Storage**: Qdrant for semantic search
- **Memory Types**: Chat conversations, facts, summaries
- **Privacy Controls**: Unrestricted mode for sensitive data
- **Semantic Search**: Context-aware memory retrieval

**Memory Module Structure:**
```
app/memory/
├── __init__.py      # Exports MemorySystem high-level interface
├── models.py        # Data models: RawMemory, FactMemory, SummaryMemory, RetrievalBudget
├── embeddings.py    # Ollama embedding provider with hash-based fallback
├── lanes.py         # Lane managers: RawLane, FactLane, SummaryLane
├── retrieval.py     # BudgetedRetriever and ContextBuilder
└── summarizer.py    # MemorySummarizer and SummarizationScheduler
```

**Persona Engine:**
- **Big Five Model**: Openness, Conscientiousness, Extraversion, Agreeableness, Neuroticism
- **Behavioral Modifiers**: Verbosity, tone, risk tolerance
- **Persona Overlays**: Optional conversation modes on top of base persona (`default`, `friend`, `coach`, `therapist`, `teacher`)
- **Dynamic Generation**: Real-time system instruction creation
- **Single Mapping Source**: One shared trait-to-instruction mapper is used across service, UI preview, and engine
- **Stable Adaptation**: Adaptive trait updates use smoothing, cooldown, and hourly caps to avoid abrupt personality swings
- **Event-Driven Learning**: Behavior analyzer now consumes runtime events (speech/replies/actions) to refine persona signals
- **Trait Persistence**: Save/load persona profiles

### 🗣️ Voice Interaction (DragonEar)

**Wake Word Detection:**
- **Engine**: Picovoice Porcupine for reliable detection
- **Models**: Pre-trained or custom wake words
- **Sensitivity**: Configurable detection threshold

**Speech-to-Text:**
- **Engine**: OpenAI Whisper (local deployment)
- **Models**: tiny, base, small, medium, large, large-v2, large-v3
- **Languages**: Multi-language support
- **Real-time**: Streaming transcription

**Text-to-Speech:**
- **Coqui TTS**: High-quality neural voices
- **System Voices**: Platform-native synthesis
- **Streaming**: Chunk-based audio generation
- **Voice Selection**: Multiple speaker options

**Integration Features:**
- **Auto-send**: Automatic transcript submission
- **Spoken Replies**: Audio response generation
- **Device Selection**: Multiple input/output devices
- **Background Processing**: Non-blocking audio handling

### ⚡ Desktop Automation

**Natural Language Control:**
- **Command Parsing**: Regex and LLM-based intent recognition
- **Action Routing**: Intelligent tool selection
- **Parameter Extraction**: Dynamic argument parsing
- **Workaround Sequencing**: Unsupported requests are decomposed into valid multi-step commands using existing actions
- **Target Label Cleanup**: On-screen text/icon labels are sanitized before routing
- **Error Handling**: Graceful failure modes

**Computer Vision:**
- **YOLOv8 Integration**: Object detection for UI elements
- **Ollama Vision**: Multimodal understanding (LLaVA models)
- **Unified Vision Fallback**: Shared AI point-locator for text/icon/color fallback
- **Candidate Ranking**: Combines YOLO + OCR candidates and ranks top targets
- **Action Verification**: Hover OCR checks and post-click region-change checks
- **Corner Region Filtering**: Corner hints are enforced as region constraints for text targeting
- **HiDPI Coordinate Mapping**: Screenshot coordinates are mapped to screen coordinates before cursor movement
- **Heuristic Targeting**: Precise control for known OS elements
- **Color Detection**: RGB and named color matching

**Safety Features:**
- **Human-in-the-loop**: Approval prompts for sensitive actions
- **Action Logging**: Complete audit trail
- **Permission System**: Granular capability controls
- **Sandbox Mode**: Testing without execution

**Supported Actions:**
- **Mouse Control**: Move, click, drag, scroll
- **Keyboard Input**: Text typing, hotkeys, shortcuts
- **Reliable Symbol Input**: URL/symbol-heavy typing auto-falls back to clipboard paste to avoid keyboard-layout corruption
- **Application Launch**: App opening and management
- **Media Control**: Play/pause/stop active music playback (global or app-specific)
- **Browser Automation**: Navigation, form filling, scraping
- **Screen Capture**: Screenshot and analysis
- **Color Detection**: Pixel-based targeting

### Intelligent Automation Workarounds (Phase 2)

When a direct single-command automation plan fails, Secretary now attempts a fallback sequence planner:

- **Sequence Decomposition**: Converts vague/unsupported prompts into a short list of supported commands.
- **Strict Validation**: Each generated step is validated against the supported tool/action allowlist before execution.
- **Step Recovery**: Invalid steps are auto-rewritten through the existing single-command generator when possible.
- **Safe Execution Model**: Steps execute in order and stop immediately on first failure.
- **Compound Quick Commands**: Handles multi-action requests like `open spotify and stop music` without waiting for LLM planning.
- **Intent-Based Browser Planning**: Browser commands are inferred from intent (new window/search/site/first result) instead of requiring exact phrasing.
- **Browser-App Respect**: Commands like `open safari and search ...` execute inside the requested browser instead of defaulting to Playwright Chromium.

### Smart Fallback System (Phase 3)

When primary automation methods fail, the **LLM-First Smart Fallback Engine** intelligently plans recovery:

**How It Works:**
1. **Primary Action Fails** → Capture error context
2. **LLM Plans Recovery** → Analyze failure, generate optimal recovery plan
3. **Execute LLM Plan** → Try each LLM-suggested approach
4. **Heuristic Fallback** → If LLM unavailable, use predefined strategies

**LLM-Planned Recovery:**
The LLM receives full context including:
- Failed action and parameters
- Error message
- System capabilities (AppleScript, URL schemes, shortcuts, AI vision)
- It generates a prioritized list of alternative approaches

**Example LLM Plan for "play music in Spotify":**
```json
[
  {"strategy": "applescript", "command": "tell application \"Spotify\" to play", "reason": "Direct control"},
  {"strategy": "url_scheme", "command": "spotify:", "reason": "Opens/focuses Spotify"},
  {"strategy": "ai_vision", "vision_prompt": "Find the large green play button", "reason": "Visual fallback"}
]
```

**Available Strategies:**
| Strategy | Description |
|----------|-------------|
| `applescript` | Direct macOS app control |
| `url_scheme` | Deep links (spotify:, music://, zoommtg://) |
| `keyboard_shortcut` | System hotkeys |
| `ai_vision` | Screenshot analysis + click |
| `spotlight` | macOS Spotlight search |
| `terminal` | Shell commands |
| `media_key` | Hardware media controls |

**Supported URL Schemes:**
- Spotify, Apple Music, Safari, Chrome, Slack, Zoom, VS Code, Terminal, Notes, Reminders, Calendar, Maps, Messages, FaceTime

**Configuration:**
```bash
SMART_FALLBACK_ENABLED=true    # Enable/disable smart fallback (default: true)
SECRETARY_VISION_ENABLED=true  # Required for AI Vision fallback
```

### Intelligent Cursor Navigation (Phase 1)

Recent reliability improvements for on-screen commands:

- **Top Candidate Strategy**: Text targeting now evaluates multiple candidates (instead of single-shot targeting).
- **Smarter Matching**: Fuzzy text matching improves label lookup for natural phrasing and partial matches.
- **Safer Clicking**: Unverified candidates are skipped for click actions.
- **Verified Hovering**: Move-to-text now requires hover verification before reporting success.
- **Corner Precision**: `top_left/top_right/bottom_left/bottom_right` constraints are applied before ranking.
- **Retina/HiDPI Alignment**: Candidate points are converted from image space to real cursor space.
- **Vision Recovery Path**: If OCR/YOLO fail, AI vision fallback can still return a click point.
- **Layout Heuristic Recovery**: For intents like `first video` or `first result`, ranked viewport click points are used when vision detection misses, and `first video` clicks are validated against URL transition (`youtube.com/watch...`) to avoid false-positive success.
- **AI Video Targeting**: `first video` actions now perform multi-attempt AI screen targeting before heuristics, with watch-URL verification after click.
- **Cleaner Prompt Extraction**: Parser trims side/corner filler words to keep target labels concise.

Typical result messages now include verification hints such as `hover_ok=true/false` and `changed=true/false` to make misses easier to debug.

### Adaptive Persona Intelligence (Phase 1)

Recent persona-system improvements:

- **Single Instruction Mapper**: One shared trait-to-instruction generator now powers engine output, service preview, and control-panel preview.
- **Mode Overlays**: Conversation modes (`friend`, `coach`, `therapist`, `teacher`) are applied as overlay instructions and optional trait nudges.
- **Smoothed Trait Adaptation**: Live trait updates now use confidence-weighted EMA smoothing to reduce noisy jumps.
- **Cooldown Protection**: Rapid back-to-back trait writes are throttled with a per-trait cooldown window.
- **Hourly Drift Cap**: A per-trait hourly absolute-change budget prevents runaway personality drift.
- **Persistent Mode Selection**: Active conversation mode is stored in assistant settings and restored on restart.
- **Event-Driven Signals**: Runtime events (`user_spoke`, `llm_replied`, `action_executed`) now feed adaptive persona signals.
- **Behavior Analyzer Lifecycle**: Analyzer starts/stops with the event bus and is rebound safely when persona user changes.
- **Sentiment Hooks**: Positive/negative text signals from user and assistant replies can influence persona adjustment.
- **Thread-Safe Writes**: Trait persistence updates are lock-protected to avoid concurrent write races.
- **UI Controls**: Mode switcher is available in both Assistant and Settings views for fast role changes.

## 🛠️ Development Guide

### Setting Up Development Environment

1. **Clone and Setup**
   ```bash
   git clone <your-repo-url>
   cd secretaryproject
   ```

2. **Start Infrastructure**
   ```bash
   docker compose up -d
   ```

3. **Configure Ollama endpoint**
   ```bash
   cp .env.example .env

   # If you use the Ollama service from docker compose (host port 11435)
   # edit .env and set:
   # OLLAMA_BASE_URL=http://localhost:11435
   ```
   If you run Ollama directly on your machine, use `http://localhost:11434` instead.

4. **Python Environment**
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

5. **GUI Development**
   ```bash
   cd desktop
   npm install
   npm run dev
   ```

### Code Structure

**Backend Architecture:**
- **Service Layer**: `app/gui/secretary_service.py` - Main orchestration
- **Routing Layer**: `app/gui/routing/` - Intent classification and routing
- **Automation Layer**: `app/automation/` - Desktop and browser control
- **Perception Layer**: `app/perception/` - Audio and visual processing
- **Memory Layer**: `app/episodic/` and `app/memory_manager.py`

**Frontend Architecture:**
- **React Components**: `desktop/src/components/`
- **State Management**: React hooks and context
- **Bridge Communication**: `desktop/electron/preload.cjs`
- **Styling**: CSS modules and inline styles

### Testing

**Unit Tests:**
```bash
python -m pytest tests/
```

**Integration Tests:**
```bash
python tests/stress_test.py
```

**GUI Tests:**
```bash
cd desktop
npm run build
```

### Debugging

**Backend Debugging:**
```bash
# Enable debug logging
export SECRETARY_DEBUG=true
python -m app.gui.secretary_bridge
```

**Frontend Debugging:**
```bash
# Electron dev tools
npm run dev  # Opens with dev tools
```

**Database Debugging:**
```bash
# Connect to PostgreSQL
psql -h localhost -U ai_user -d ai_db
```

## 🔒 Security & Privacy

### Data Handling
- **Local Processing**: All LLM inference happens locally via Ollama
- **Encrypted Storage**: Sensitive data encrypted at rest
- **Memory Privacy**: Configurable data retention policies
- **Audit Logging**: Complete action audit trail

### Permission Model
- **Explicit Approval**: All automation actions require user approval
- **Capability Scoping**: Granular permission controls
- **Sandbox Mode**: Testing without execution
- **Audit Trail**: Complete action logging

### Privacy Features
- **Identity Protection**: Placeholder system for sensitive data
- **Data Anonymization**: Automatic PII detection and masking
- **Local-First**: No cloud dependencies for core functionality
- **Opt-in Analytics**: Optional usage analytics

## ⚡ Performance Optimization

### Memory Management
- **Vector Store Optimization**: Efficient similarity search
- **Context Windowing**: Intelligent context management
- **Memory Summarization**: Automatic memory compression
- **Cache Management**: Intelligent caching strategies

### Processing Optimization
- **Async Processing**: Non-blocking operations
- **Batch Processing**: Efficient bulk operations
- **Resource Management**: CPU/GPU resource allocation
- **Connection Pooling**: Database connection optimization

### GUI Performance
- **React Optimization**: Virtual DOM and memoization
- **Electron Optimization**: Main/renderer process separation
- **Bridge Optimization**: Efficient IPC communication
- **Resource Loading**: Lazy loading and code splitting

## 📊 Monitoring & Analytics

### System Metrics
- **Health Monitoring**: LLM, database, and vector store health
- **Performance Metrics**: Response times and throughput
- **Resource Usage**: CPU, memory, and disk utilization
- **Error Tracking**: Error rates and types

### Usage Analytics
- **Action Tracking**: Automation action frequency
- **Voice Usage**: Wake word and command statistics
- **Memory Usage**: Memory retrieval effectiveness
- **User Interaction**: GUI interaction patterns

### Logging
- **Structured Logging**: JSON-formatted logs
- **Log Levels**: DEBUG, INFO, WARNING, ERROR
- **Log Rotation**: Automatic log rotation
- **Log Aggregation**: Centralized log collection

## 🚨 Troubleshooting

### Common Issues

**LLM Connection Issues:**
```bash
# Check local Ollama status
curl http://localhost:11434/api/tags

# Check docker compose Ollama status
curl http://localhost:11435/api/tags

# Restart Ollama
docker compose restart ollama
```

**Database Connection Issues:**
```bash
# Check PostgreSQL status
docker compose logs postgres

# Reset database
docker compose down
docker volume rm secretaryproject_postgres_data
docker compose up -d
```

**Voice Recognition Issues:**
```bash
# Check audio devices
python -c "import pyaudio; p = pyaudio.PyAudio(); print([p.get_device_info_by_index(i) for i in range(p.get_device_count())])"

# Test wake word
python -m app.perception.audio
```

**Automation Permission Issues:**
```bash
# macOS: Grant accessibility permissions
# System Preferences > Security & Privacy > Privacy > Accessibility

# Linux: Add user to input group
sudo usermod -a -G input $USER
```

**Cursor Targeting Misses / Wrong Clicks:**
```bash
# Increase retry frames for dynamic UI transitions
SECRETARY_YOLO_RETRY_FRAMES=1
SECRETARY_YOLO_RETRY_INTERVAL=0.25

# Raise confidence if false positives are frequent
SECRETARY_VISION_MIN_CONF=0.35

# Limit YOLO noise on crowded screens
SECRETARY_YOLO_MAX_BOXES=12
```
- If responses report `none passed verification`, candidates were found but no candidate could be safely verified.
- Prefer commands with explicit hints (for example: corner and color) when multiple similar labels are visible.
- Use the correct corner phrase for the intended text location (for example, macOS app menu text like `Electron` is typically in the top-left menu bar).

**"First Video" Clicks Not Opening a Video:**
```bash
# Enable AI-first video targeting + URL verification flow
SECRETARY_VISION_ENABLED=true
OLLAMA_VISION_MODEL=llava
SECRETARY_VISION_MIN_CONF=0.25
```
- Success responses for this path include `watch_url=true`.
- If it still fails, the action now returns an explicit failure instead of a false success.

### Performance Issues

**High Memory Usage:**
- Reduce `ASSISTANT_MEMORY_SNIPPET_LIMIT`
- Lower `ASSISTANT_CONTEXT_WINDOW`
- Disable semantic memory if not needed

**Slow Response Times:**
- Use smaller LLM models
- Reduce `ASSISTANT_FILE_CONTEXT_MAX_CHARS`
- Optimize YOLO model selection

**GUI Performance:**
- Reduce event monitor refresh rate
- Disable auto-scroll for event logs
- Limit log retrieval count

### Getting Help

**Documentation:**
- Check this README for configuration details
- Review code comments and docstrings
- Examine example configurations

**Community:**
- GitHub Issues: Report bugs and request features
- Discussions: Ask questions and share experiences
- Wiki: Community-contributed documentation

**Debugging Tools:**
- Enable debug logging
- Use browser developer tools
- Check system logs and metrics

## 📚 Additional Resources

### External Dependencies
- **Ollama**: https://ollama.ai - Local LLM inference
- **Qdrant**: https://qdrant.tech - Vector database
- **PostgreSQL**: https://postgresql.org - Relational database
- **Electron**: https://electronjs.org - Desktop app framework
- **React**: https://reactjs.org - UI framework

### Model Recommendations
- **General Purpose**: `llama3:8b-instruct-q4_0`
- **Code Tasks**: `codellama:7b-instruct-q4_0`
- **Fast Inference**: `mistral:7b-instruct-q4_0`
- **Vision Tasks**: `llava:7b-v1.6-mistral-q4_0`

### Hardware Requirements
- **Minimum**: 8GB RAM, 4 CPU cores, 10GB storage
- **Recommended**: 16GB RAM, 8 CPU cores, 50GB storage, GPU for vision
- **Optimal**: 32GB RAM, 16 CPU cores, 100GB storage, dedicated GPU

### Scaling Considerations
- **Single User**: Default configuration works well
- **Multi-User**: Consider separate databases and models
- **Enterprise**: Implement user management and resource quotas
- **Cloud Deployment**: Container orchestration with Kubernetes

---

**License**: MIT License - See [LICENSE](LICENSE) file for details

**Contributing**: We welcome contributions. Open an issue or submit a pull request.

**Changelog**: No dedicated `CHANGELOG.md` is tracked yet; use Git history/releases for recent changes.
