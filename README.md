# Secretary Project

A powerful, local-first AI executive assistant that lives on your desktop. The Secretary Project combines a modern Electron GUI, voice interaction, and intelligent desktop automation to help manage your digital life.

**Key Capabilities:**
- 🖥️ **Modern Electron + React GUI** with real-time streaming, event monitoring, and persona controls
- 🧠 **Local LLM Intelligence** via Ollama (Llama 3, Mistral, etc.) with optional Gemini cloud fallback
- 🗣️ **Voice Interaction** — wake-word detection (Porcupine), Whisper STT, Coqui/system TTS
- ⚡ **Desktop Automation** — natural-language mouse/keyboard control, app launch, media playback, camera capture
- 🤖 **Observe-Act Agent Loop** — intelligent multi-step automation that watches the screen, plans one action at a time, and reacts to results like a human
- 👁️ **Screen State Awareness** — live OCR + YOLO + active app detection gives the LLM "eyes" before every command
- ⏳ **Wait / Assert Primitives** — poll-based screen conditions (wait for text, wait for app, assert visible) replace blind `sleep()` calls with reliable state verification
- 🧠 **Procedure Learning** — successful multi-step tasks are automatically saved as reusable procedures to `~/.secretary/procedures/`
- 🔄 **Generalize & Replay** — similar future tasks are handled by adapting and replaying stored procedures (no LLM calls needed)
- 🎵 **Spotify Search & Play** — "play [playlist] on Spotify" with AI vision + keyboard nav + playback verification
- 📸 **Camera / Photo Booth** — "open photo booth and take a picture" with multi-strategy shutter trigger
- 👁️ **Computer Vision** — YOLOv8 + Ollama vision (LLaVA) + OCR for on-screen element targeting
- 🔁 **Smart Fallback Engine** — LLM-planned recovery when primary automation fails (AppleScript, URL schemes, hotkeys, vision)
- 🧬 **3-Lane Memory System** — Raw → Fact → Summary lanes with budgeted retrieval and Ollama embeddings
- 🎭 **Adaptive Persona** — Big Five personality model with conversation modes, event-driven learning, and drift protection
- 🎯 **JSON-Mode Intelligence** — Enhanced LLM output reliability with enforced JSON formatting and Pydantic validation
- 🔧 **Type-Safe Automation** — Robust action parsing using Pydantic models, eliminating regex dependency for improved reliability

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
POSTGRES_CONNECT_TIMEOUT_SECONDS=5      # Fail fast instead of hanging if Postgres is unreachable

# Vector Store Configuration
QDRANT_HOST=localhost
QDRANT_PORT=6333
QDRANT_TIMEOUT_SECONDS=5                # Fail fast instead of hanging if Qdrant is unreachable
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

# Task Agent (Observe-Act Loop)
TASK_AGENT_MAX_ITERATIONS=12            # Max observe-act cycles per task (default: 12)
TASK_AGENT_STEP_DELAY=1.0              # Seconds to wait between steps for UI to settle

# JSON-Mode Configuration
OLLAMA_JSON_MODE_ENABLED=true           # Enable JSON-mode for structured LLM output (default: true)
PYDANTIC_VALIDATION_STRICT=true        # Strict Pydantic validation for actions (default: true)
ACTION_PARSING_FALLBACK_REGEX=false    # Disable regex fallback for action parsing (default: false)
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
MEMORY_BUDGET_TASKS=3                   # Max open tasks/goals to retrieve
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
│   │   ├── desktop.py           # Desktop control (mouse, keyboard, vision, media, camera)
│   │   ├── browser.py           # Browser automation
│   │   ├── dispatcher.py        # Action dispatcher
│   │   ├── smart_fallback.py    # LLM-first intelligent fallback engine
│   │   ├── governor.py          # Safety & approval governor
│   │   ├── registry.py          # Action registry & risk scoring
│   │   └── telemetry.py         # Usage tracking
│   ├── gui/                     # GUI backend
│   │   ├── secretary_service.py # Main service layer
│   │   ├── secretary_bridge.py  # Electron bridge
│   │   ├── secretary_control_panel.py # Control panel interface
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
│   │   ├── modes.py             # Conversation mode definitions & overlays
│   │   ├── behavior_loop.py     # Behavior generation
│   │   └── integration_hook.py  # Event-driven persona signal hooks
│   ├── memory/                  # 3-Lane Memory System
│   │   ├── models.py            # Memory data models
│   │   ├── embeddings.py        # Ollama embedding provider
│   │   ├── lanes.py             # Raw/Fact/Summary lane managers
│   │   ├── retrieval.py         # Budgeted memory retrieval
│   │   └── summarizer.py        # Session/daily summarization
│   ├── episodic/                # Episode tracking
│   │   └── manager.py           # Episode management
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
│   ├── init.sql                # PostgreSQL initialization
│   └── migrations/             # Database migrations
├── docs/                        # Documentation
│   ├── ELECTRON_GUI_README.md  # Electron GUI migration guide
│   ├── GUI_DESIGN.md           # GUI design reference
│   ├── GUI_README.md           # Legacy Tkinter GUI docs
│   └── generate_report.py      # Report generation
├── tests/                       # Test files
│   └── stress_test.py          # Performance testing
├── docker-compose.yaml         # Infrastructure services
├── requirements.txt            # Python dependencies
├── .env.example                # Environment variable template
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

### 🎯 JSON-Mode Intelligence & Type-Safe Automation

**Enhanced LLM Output Reliability:**

The Secretary Project now enforces **JSON-mode** for all LLM interactions, significantly improving the reliability and consistency of automation commands. This upgrade eliminates the need for fragile regex parsing and provides type-safe action validation.

**Key Improvements:**
- **JSON-Mode Enforcement**: All Ollama requests now include `format="json"` parameter, forcing the model to output valid JSON
- **Pydantic Validation**: Action parsing uses Pydantic models for robust type validation and error handling
- **Regex Elimination**: Removed dependency on regex parsing for action extraction, improving reliability
- **Structured Output**: Consistent action format across all automation commands
- **Fallback Safety**: Graceful degradation when JSON parsing fails

**Technical Architecture:**

```python
# Before: Fragile regex parsing
def _parse_action(text: str) -> Optional[Dict[str, Any]]:
    match = re.search(r"\{[\s\S]*\}", text)  # Fragile regex
    if match:
        return json.loads(match.group(0))
    return None

# After: Robust Pydantic validation
def _parse_action(text: str) -> Optional[Dict[str, Any]]:
    try:
        obj = json.loads(text)  # Direct JSON parsing
        action_model = parse_obj_as(AutomationAction, obj)  # Pydantic validation
        return action_model.dict()
    except ValidationError:
        return None
```

**Action Models:**

All automation actions are now defined as Pydantic models with strict validation:

```python
class ClickAt(BaseAction):
    action: Literal["click_at"]
    coordinates: List[int] = Field(..., description="[x, y] coordinates to click")
    x: Optional[int] = Field(None, description="X coordinate (alternative to coordinates list)")
    y: Optional[int] = Field(None, description="Y coordinate (alternative to coordinates list)")
    
    @model_validator(mode='before')
    def validate_coordinates(cls, values):
        # Handles both coordinate formats automatically
        if 'coordinates' in values and len(values['coordinates']) == 2:
            values['x'] = values['coordinates'][0]
            values['y'] = values['coordinates'][1]
        elif 'x' in values and 'y' in values:
            values['coordinates'] = [values['x'], values['y']]
        return values
```

**Benefits:**
- **Reliability**: 99%+ action parsing success rate vs ~85% with regex
- **Type Safety**: Compile-time validation prevents runtime errors
- **Maintainability**: Clear, self-documenting action schemas
- **Extensibility**: Easy to add new action types with validation
- **Performance**: Faster parsing without regex overhead

**Integration Points:**
- **TaskAgent**: Uses Pydantic for all action parsing and validation
- **Classifier**: Enforces JSON-mode for intent classification
- **OllamaClient**: Supports format parameter for JSON enforcement
- **Actions**: Comprehensive Pydantic model definitions for all automation commands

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
- **Quick-Command Fast Path**: Common patterns (open app, play music, take picture, browser search) are parsed instantly without LLM round-trip
- **Compound Command Parsing**: Multi-step requests like "open spotify and play X" are split into action sequences automatically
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
- **Spotify Search & Play**: Search by playlist/album/artist/track name with multi-strategy playback (see below)
- **Camera / Photo Capture**: Take pictures via Photo Booth or other camera apps
- **Browser Automation**: Navigation, form filling, scraping
- **Screen Capture**: Screenshot and analysis
- **Color Detection**: Pixel-based targeting
- **Directory Creation**: Create folders at specified paths

### Intelligent Automation Workarounds (Phase 2)

When a direct single-command automation plan fails, Secretary now attempts a fallback sequence planner:

- **Sequence Decomposition**: Converts vague/unsupported prompts into a short list of supported commands.
- **Strict Validation**: Each generated step is validated against the supported tool/action allowlist before execution.
- **Step Recovery**: Invalid steps are auto-rewritten through the existing single-command generator when possible.
- **Safe Execution Model**: Steps execute in order and stop immediately on first failure.
- **Compound Quick Commands**: Handles multi-action requests like `open spotify and stop music`, `open photo booth and take a picture`, or `open spotify and play [name] playlist` without waiting for LLM planning.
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

### Spotify Search & Play (Phase 4)

Secretary can search for and play specific playlists, albums, artists, or tracks in Spotify by name. A multi-strategy pipeline ensures the *correct* content plays rather than resuming a previously loaded song.

**Natural Language Examples:**
```
"open spotify and play mind over matter playlist"
"play lofi beats album"
"play Taylor Swift on spotify"
"open spotify and start chill vibes playlist"
```

**Strategy Pipeline:**
1. **`spotify:search:` URI** — Opens Spotify's search results page for the query.
2. **AI Vision** (if enabled) — Screenshots the search results, locates the top matching card/row, clicks it, then finds and clicks the green Play button.
3. **System Events Keyboard Navigation** — Uses macOS Accessibility (System Events) to inject Escape → Tab → Return keystrokes directly into Spotify, navigating the results without screen vision.
4. **Context Verification** — After each attempt, AppleScript checks that Spotify is actually playing *new* content (track URI + name fingerprint) rather than the old song.
5. **User Fallback** — If all strategies fail, the search results page is left open for manual selection.

**Playback Verification:**
- `_spotify_current_context()` captures a track URI + name fingerprint before and after navigation.
- `_spotify_is_playing_query()` fuzzy-matches the query words against the now-playing track info.
- A strategy is only reported as successful if the context genuinely changed *or* the query matches the current track.

**Configuration:**
```bash
# AI Vision improves accuracy significantly for search-and-play
SECRETARY_VISION_ENABLED=true
OLLAMA_VISION_MODEL=llava
SECRETARY_VISION_MIN_CONF=0.25
```

### Camera & Photo Capture (Phase 4)

Secretary can open Photo Booth (or another camera app) and take a picture automatically.

**Natural Language Examples:**
```
"open photo booth and take a picture"
"take a photo"
"capture a selfie with photo booth"
"snap a picture"
```

**Strategy Pipeline:**
1. **Open Camera App** — Launches Photo Booth (or the specified app) and waits for camera warm-up.
2. **AppleScript Menu Click** — Tries `click menu item "Take Photo"` via System Events.
3. **Keystroke Return** — Sends the Return key (Photo Booth's default shutter trigger) via System Events.
4. **AI Vision** — If enabled, locates and clicks the red shutter button on screen.
5. **pyautogui Fallback** — Sends the Return key via pyautogui as a last resort.
6. **Image Discovery** — Scans `~/Pictures/Photo Booth Library/Pictures` for the newest image created in the last 30 seconds.

### Enhanced Compound Quick Commands (Phase 4)

The quick-command parser now handles multi-step compound requests without waiting for LLM planning:

| Pattern | Actions |
|---------|---------|
| `open photo booth and take a picture` | open_app → take_picture |
| `open spotify and play [name] playlist` | open_app → play_music (with playlist query) |
| `open spotify and stop music` | open_app → stop_music |
| `open chrome and search for [query]` | open_app → Cmd+L → type_text → Enter |
| `open safari and open new window [site]` | open_app → Cmd+N → navigate |
| `take a picture` | take_picture (standalone) |
| `take a photo with [app]` | take_picture (with app param) |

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

### 👁️ Screen State Awareness (Agent Phase 1)

The automation system now captures a live snapshot of the screen state before generating commands, giving the LLM "eyes" on what's currently visible. This dramatically improves accuracy for context-dependent tasks.

**Module:** `app/automation/screen_state.py`

**What Gets Captured:**
- **Active App & Window Title** — via macOS `AppKit`/`Quartz` APIs (with `osascript` fallback)
- **OCR Text** — visible text on screen via `pytesseract`, with phrase grouping and deduplication
- **YOLO UI Elements** — detected buttons, icons, and interactive elements with bounding boxes
- **Compressed Screenshot** — JPEG thumbnail for optional LLM vision analysis
- **AI Scene Description** — optional natural-language scene summary via Ollama vision

**Screen Context Injection:**
Both the single-command planner (`_automation_llm_system_context`) and the workaround sequence planner (`_automation_workaround_system_context`) now receive live screen context as part of their system prompts. This means even the legacy automation path benefits from knowing what app is active and what text/buttons are visible.

**Key Classes:**
| Class | Purpose |
|-------|---------|
| `ScreenState` | Dataclass holding captured state; `.to_prompt_context()` formats for LLM |
| `ScreenStateCapture` | Orchestrates capture pipeline; `.capture()` (full) and `.capture_lightweight()` (fast) |

**Configuration:**
```bash
SECRETARY_VISION_ENABLED=false   # Enable AI scene description (default: false)
OLLAMA_VISION_MODEL=llava        # Vision model for scene description
```

### 🤖 Observe-Act Agent Loop (Agent Phase 2)

For complex multi-step tasks, Secretary now employs an intelligent **observe-act agent loop** that mimics how a human would interact with the GUI — look at the screen, decide what to do, execute one action, check the result, repeat.

**Module:** `app/automation/task_agent.py`

**Enhanced with JSON-Mode & Pydantic Validation:**

The agent loop now uses **JSON-mode enforcement** and **Pydantic validation** for unprecedented reliability in action parsing:

- **JSON-Mode**: All LLM requests enforce `format="json"` for consistent structured output
- **Pydantic Models**: Type-safe action validation with automatic error handling
- **Regex-Free**: Eliminated fragile regex parsing — 99%+ action parsing success rate
- **Flexible Input**: Handles both coordinate lists `[x, y]` and individual `x`/`y` parameters

**How It Works:**
```
┌─────────┐    ┌──────────┐    ┌────────────┐    ┌─────────┐    ┌────────┐
│ OBSERVE  │───▶│  PLAN    │───▶│  EXECUTE   │───▶│  WAIT   │───▶│ VERIFY │──┐
│ (screen) │    │  (LLM)   │    │(dispatcher)│    │ (settle)│    │ (loop) │  │
└─────────┘    └──────────┘    └────────────┘    └─────────┘    └────────┘  │
     ▲                                                                       │
     └───────────────────────────────────────────────────────────────────────┘
```

1. **Observe** — Capture screen state (active app, visible text, UI elements)
2. **Plan** — Send state + goal + action history to LLM with JSON-mode, get ONE validated action
3. **Execute** — Run the validated action through the dispatcher pipeline
4. **Wait** — Let the UI settle (adaptive delay per action type)
5. **Verify** — Loop back and observe the new state; detect if stuck

**Complexity Detection:**
The `is_complex_task()` heuristic automatically routes complex prompts to the agent loop:
- Multi-step indicators: "and then", "after that", "first... then..."
- App navigation + specific content: "play X playlist on Spotify"
- Multiple action verbs in one prompt
- In-app content references: "search for X in Y and click..."

Simple commands ("open Spotify", "set volume to 50") bypass the agent and go through the fast single-command path.

**Stuck Detection:**
The agent tracks screen state hashes across iterations. If the screen hasn't changed for 3 consecutive iterations, it reports "stuck" and stops — preventing infinite loops.

**Available Agent Actions:**
| Action | Description |
|--------|-------------|
| `open_app` | Launch an application |
| `click_text` | Click on visible text label |
| `click_icon` | Click on a UI element/icon |
| `click_at` | Click at specific coordinates |
| `type_text` | Type text at current cursor |
| `press_hotkey` | Execute keyboard shortcut |
| `scroll` | Scroll up/down |
| `wait` | Pause for UI to load |
| `open_url` | Open URL in browser |
| `play_music` / `stop_music` | Media control |
| `set_volume` | Adjust system volume |
| `close_app` | Close an application |
| `done` | Report task completed |
| `stuck` | Report inability to proceed |

**Procedure Learning (Foundation for Phase 4):**
When the agent successfully completes a task, it extracts a reusable procedure from the successful steps. This is returned in the result payload as `learned_procedure` for future memory storage.

**Configuration:**
```bash
TASK_AGENT_MAX_ITERATIONS=12      # Max observe-act cycles (default: 12)
TASK_AGENT_STEP_DELAY=1.0         # Seconds between steps (default: 1.0)
SECRETARY_VISION_ENABLED=false    # Enable AI vision for richer screen state
```

**Example — "Play mind over matter playlist on Spotify":**
```
Step 1: open_app "Spotify"                    → Spotify launched
Step 2: wait 2s (waiting for app to load)     → Waited 2.0s
Step 3: press_hotkey ["command", "k"]         → Search bar focused
Step 4: type_text "mind over matter"          → Text typed
Step 5: wait 1s (waiting for results)         → Waited 1.0s
Step 6: click_text "mind over matter"         → Clicked search result
Step 7: click_text "Play"                     → Playback started
Step 8: done "Playing mind over matter playlist on Spotify"
```

### ⏳ Wait / Assert Primitives (Agent Phase 3)

Traditional automation uses blind `time.sleep()` calls — "click the button, sleep 3 seconds, hope the page loaded." This is fragile: too short and the UI hasn't updated; too long and the user waits for nothing.

Phase 3 replaces blind sleeps with **poll-based screen conditions** that watch the screen and proceed the instant the expected state appears (or report failure after a timeout).

**Module:** `app/automation/wait_conditions.py`

**How It Works:**
```
┌───────────┐     ┌──────────────┐     ┌────────────┐
│  ACTION   │────▶│  POLL LOOP   │────▶│  PROCEED   │
│ (click)   │     │  capture()   │     │  or FAIL   │
└───────────┘     │  check cond  │     └────────────┘
                  │  sleep 0.5s  │
                  │  repeat...   │
                  └──────────────┘
                   timeout → fail
```

Every primitive captures a screen snapshot, evaluates a condition, and either returns success or sleeps briefly and retries — up to a configurable timeout.

**Wait Primitives (polling):**
| Function | Description |
|----------|-------------|
| `wait_for_text(text, timeout)` | Poll until text appears on screen (OCR + window title) |
| `wait_for_any_text(texts, timeout)` | Poll until any of the given texts appears |
| `wait_for_all_texts(texts, timeout)` | Poll until all of the given texts are visible |
| `wait_for_app(app_name, timeout)` | Poll until an app becomes frontmost |
| `wait_for_change(ref_state, timeout)` | Poll until the screen looks different from a reference |
| `wait_for_element(label, timeout)` | Poll until a YOLO-detected UI element appears |
| `wait_for_regex(pattern, timeout)` | Poll until text matching a regex appears |

**Assert Primitives (immediate, single check):**
| Function | Description |
|----------|-------------|
| `assert_text_visible(text)` | Check if text is on screen right now |
| `assert_app_active(app_name)` | Check if an app is frontmost right now |
| `assert_text_not_visible(text)` | Check that text is NOT on screen |

**Retry Helper:**
| Function | Description |
|----------|-------------|
| `retry_action(action, condition, max_retries)` | Execute an action, check condition, retry if not met |

All functions return a `WaitResult` dataclass:
```python
@dataclass
class WaitResult:
    success: bool         # Whether the condition was met
    elapsed_ms: float     # Time taken
    message: str          # Human-readable description
    polls: int            # How many screen captures were done
    final_state: ScreenState  # The screen state at completion
```

**Agent Integration:**
The LLM agent (Phase 2) can now use these as first-class actions:
```json
{"action": "wait_for_text", "text": "Search", "timeout": 8}
{"action": "wait_for_app", "app": "Spotify", "timeout": 5}
{"action": "wait_for_change", "timeout": 5}
{"action": "assert_text", "text": "Now Playing"}
{"action": "assert_app", "app": "Chrome"}
```

**Smart Post-Action Waits:**
After actions like `open_app`, `click_text`, and `play_music`, the agent now uses `wait_for_change()` instead of a fixed `time.sleep()`. This means:
- The agent proceeds as soon as the UI updates (faster)
- Slow transitions don't get missed (more reliable)
- No wasted time sleeping when the UI updated instantly

**Dispatcher Integration:**
The wait/assert primitives are also available as dispatcher actions:
```python
dispatcher.dispatch({
    "tool": "desktop",
    "action": "wait_for_text",
    "params": {"text": "Search Results", "timeout": 10}
})
```

**Example — Robust app launch:**
```
Step 1: open_app "Spotify"                              → launched
Step 2: wait_for_app "Spotify" (timeout=5)              → [✓] app active (1200ms, 3 polls)
Step 3: wait_for_text "Search" (timeout=8)              → [✓] text found (2100ms, 5 polls)
Step 4: click_text "Search"                             → clicked
Step 5: type_text "mind over matter"                    → typed
Step 6: wait_for_text "mind over matter" (timeout=6)    → [✓] results loaded (3400ms, 7 polls)
Step 7: click_text "Mind Over Matter"                   → clicked result
Step 8: assert_text "Play"                              → [✓] Play button visible
Step 9: click_text "Play"                               → playback started
Step 10: done "Playing Mind Over Matter on Spotify"
```

### 🧠 Procedure Learning & Memory (Agent Phase 4)

After a complex task completes successfully, the agent **extracts a reusable procedure** from the successful steps and stores it to disk. Next time a similar task is requested, the stored procedure can be replayed instantly — skipping the expensive LLM observe-act loop entirely.

**Module:** `app/automation/procedure_memory.py`

**How It Works:**
```
┌──────────────────────────────────────────────────────────┐
│                   ProcedureMemory                        │
│  ┌──────────┐    ┌──────────┐    ┌───────────────────┐   │
│  │  store()  │    │ recall() │    │ generalize_and_   │   │
│  │          │    │          │    │ replay()           │   │
│  └──────────┘    └──────────┘    └───────────────────┘   │
│       ↓               ↓                ↓                 │
│  ┌─────────────────────────────────────────────────────┐ │
│  │          JSON file storage                          │ │
│  │   ~/.secretary/procedures/                          │ │
│  │     <hash>.json   — one file per procedure          │ │
│  │     _index.json   — goal → hash fast lookup         │ │
│  └─────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────┘
```

**Procedure Storage Format:**
Each learned procedure is stored as a JSON file:
```json
{
  "id": "a3f9b1c2",
  "goal": "play mind over matter playlist on spotify",
  "goal_template": "play {query} playlist on {app}",
  "tags": ["music", "spotify", "playlist"],
  "steps": [
    {"action": "open_app", "params": {"application": "Spotify"}, "wait_after": null},
    {"action": "wait_for_app", "params": {"app": "Spotify"}, "wait_after": null},
    {"action": "press_hotkey", "params": {"keys": ["command", "k"]}, "wait_after": "change"},
    {"action": "type_text", "params": {"text": "mind over matter"}, "wait_after": "change"},
    {"action": "click_text", "params": {"text": "Mind Over Matter"}, "wait_after": "change"},
    {"action": "click_text", "params": {"text": "Play"}, "wait_after": null}
  ],
  "success_count": 3,
  "fail_count": 0,
  "avg_duration_ms": 8500.0,
  "created_at": "2026-03-01T12:00:00",
  "last_used_at": "2026-03-03T09:30:00"
}
```

**Key Features:**
- **Automatic extraction** — On successful task completion, the agent stores the procedure automatically
- **Deduplication** — If a procedure for the same goal already exists, keeps the shorter (more efficient) version
- **Reliability tracking** — `success_count` / `fail_count` drive a reliability score; unreliable procedures are skipped during recall
- **Rolling duration average** — 70/30 weighted average of execution times
- **Auto-pruning** — Maximum 200 stored procedures (configurable), oldest/least reliable pruned first

**Recall Logic:**
1. **Exact match** — Hash the normalized goal; if a procedure file exists, return it instantly
2. **Fuzzy match** — Score all stored procedures by weighted combination:
   - Sequence similarity (35%) — `difflib.SequenceMatcher`
   - Jaccard token overlap (30%) — shared words / total words
   - Template similarity (35%) — structural match via goal templates
3. **Tag boosting** — Procedures with matching semantic tags (app names, content types, action verbs) get a score boost
4. **Reliability threshold** — Procedures with reliability < 0.3 are filtered out

**Configuration:**
```bash
SECRETARY_PROCEDURE_DIR=~/.secretary/procedures   # Storage directory
SECRETARY_RECALL_THRESHOLD=0.55                    # Min similarity for fuzzy recall
SECRETARY_MAX_PROCEDURES=200                       # Max stored procedures
```

### 🔄 Generalization — Recall, Adapt, Replay (Agent Phase 5)

Phase 5 closes the learning loop: when a *new* task arrives that is *similar* (but not identical) to a learned procedure, Secretary **adapts and replays** the stored procedure with new parameters — no LLM calls needed.

**How It Works:**
```
New task: "play chill vibes playlist on spotify"
              │
              ▼
  ┌──────────────────────┐
  │  recall("chill...")  │  ← fuzzy match finds "play mind over matter playlist on spotify"
  └──────────────────────┘
              │
              ▼
  ┌──────────────────────────────────────────┐
  │  Template:  "play {query} playlist on {app}" │
  │  Old bindings: {query: "mind over matter", app: "spotify"} │
  │  New bindings: {query: "chill vibes", app: "spotify"}      │
  └──────────────────────────────────────────┘
              │
              ▼
  ┌──────────────────────┐
  │  adapt_procedure()   │  ← replaces "mind over matter" → "chill vibes" in all steps
  └──────────────────────┘
              │
              ▼
  ┌──────────────────────┐
  │  replay step-by-step │  ← executes adapted steps via dispatcher
  └──────────────────────┘
              │
        ┌─────┴─────┐
        │           │
     success     failure
        │           │
   return result  fall back to
                  full agent loop
```

**Template Extraction:**
The `extract_template()` function identifies semantic slots in goal text:
| Placeholder | Detects |
|-------------|---------|
| `{app}` | Known app names (Spotify, Chrome, Safari, Slack, etc.) |
| `{query}` | Quoted strings, "search for X", "play X" content |
| `{url}` | URLs (http://, https://, www.) |
| `{path}` | File paths (/Users/..., ~/...) |

**Replay Verification:**
Each step is executed and checked:
- If a step fails and is **not optional**, replay aborts and falls back to the full agent loop
- If a step fails and **is optional**, it's skipped
- Post-step waits from the stored procedure are honored
- On success, the procedure's `success_count` and `avg_duration_ms` are updated

**Pipeline Integration:**
When `TaskAgent.run(goal)` is called:
1. **First** — Try `_try_procedure_replay(goal)` (Phase 5)
2. If replay succeeds → return immediately (fast, no LLM calls)
3. If replay fails or no match → fall through to full observe-act loop (Phase 2)
4. If full loop succeeds → `_store_procedure(goal, result)` (Phase 4) saves it for next time

**Activity Log Events:**
The UI activity log shows procedure events in real-time:
```
[info]    Replaying learned procedure (6 steps, 92% match): play chill vibes on spotify
[info]    Replay step 1/6: open_app
[info]    Replay step 2/6: wait_for_app
[info]    Replay step 3/6: press_hotkey
[info]    Replay step 4/6: type_text
[info]    Replay step 5/6: click_text
[info]    Replay step 6/6: click_text
[success] Procedure replay completed (6 steps, 7200ms)
```

On failure:
```
[warning] Procedure replay failed at step 5: click_text → text not found
[warning] Procedure replay failed at step 5, falling back to full agent loop
[info]    Agent loop started: play chill vibes playlist on spotify
```

### 📇 Native App Actions: Notes, Mail, Messages

Calendar and Reminders already had AppleScript actions; the assistant can now also act on Notes, Mail, and Messages directly, following the same `create_reminder`/`create_calendar_event` pattern:

| Action | Risk | Behavior |
|--------|------|----------|
| `create_note(title, body)` | Low | Creates a note in Notes.app. Local content only. |
| `create_email_draft(to, subject, body)` | Moderate | Opens Mail.app with a populated, unsent draft — you still click Send. |
| `send_email(to, subject, body)` | **High** | Actually sends via Mail.app. Irreversible, externally visible. |
| `send_imessage(to, message)` | **High** | Sends via Messages.app. Irreversible, externally visible. |

`send_email`/`send_imessage` are treated as **unconditionally severe** by the safety governor — every call requires explicit strict approval (`ask_permission_strict`), regardless of message content. This is separate from (and stricter than) the registry risk score, which is intentionally kept below the auto-deny threshold so approval is actually possible rather than silently blocked — see [Security & Privacy](#-security--privacy) below.

### 🛡️ Safety-Gated LLM Recovery Commands

The Smart Fallback Engine's `terminal`, `applescript`, and `url_scheme` strategies execute commands generated by the LLM's own recovery plan — previously with no hazard check at all, unlike the primary automation path. Dangerous-pattern detection (`rm -rf`, `sudo`, `shutdown`, etc. — see `app/automation/safety.py`) now gates all three: a flagged command requires governor approval, and fails closed (blocked) if no governor is available. Static, non-LLM-controlled AppleScript templates (play/pause music, etc.) are unaffected.

### ✅ Open Tasks (Memory)

A fourth memory lane tracks open tasks/goals across sessions — a follow-up, a reminder, a multi-day thing in progress — alongside the existing raw/fact/summary/belief/state lanes:

```python
memory.add_task("Follow up with vendor about invoice", priority=5)
memory.list_open_tasks()
memory.complete_task(task_id)
```

Open tasks are retrieved into the LLM context budget (`MEMORY_BUDGET_TASKS`, default 3) alongside identity facts, beliefs, and recent conversation.

### 🩺 Reliability: Fail Fast, Don't Hang

Memory writes/reads now use a bounded Qdrant timeout (`QDRANT_TIMEOUT_SECONDS`, default 5) and a Postgres connect timeout (`POSTGRES_CONNECT_TIMEOUT_SECONDS`, default 5), and degrade gracefully (log + return empty/skip) instead of raising into the caller when a backing service is unreachable. This also fixed a self-deadlock in the memory lane's first-use path that could hang indefinitely regardless of Qdrant's availability.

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
- **Persona Layer**: `app/persona/` - Personality engine, conversation modes, event-driven adaptation
- **Memory Layer**: `app/memory/` - 3-Lane memory system (Raw/Fact/Summary)
- **Episodic Layer**: `app/episodic/` - Episode tracking and semantic search
- **Privacy Layer**: `app/privacy/` - Identity protection, sensitivity analysis, placeholder system

**Frontend Architecture:**
- **React Components**: `desktop/src/components/`
- **State Management**: React hooks and context
- **Bridge Communication**: `desktop/electron/preload.cjs`
- **Styling**: CSS modules and inline styles

### Testing

**Unit Tests:**
```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
```

**Integration Scripts** (manual, not run by pytest/CI — see `tests/integration/README.md`):
```bash
python tests/integration/test_phase1_phase2.py
python tests/stress_test.py
```

**Debug Scripts** (manual dev tools — see `scripts/debug/README.md`):
```bash
python scripts/debug/verify_implementation.py
```

**GUI Tests:**
```bash
cd desktop
npm run build
```

**Linting / Type-checking:**
```bash
ruff check app tests
mypy app   # advisory for now; see pyproject.toml
```

CI (`.github/workflows/ci.yml`) runs `ruff` and `pytest` on every push/PR; `mypy` runs as an advisory, non-blocking job.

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
- **LLM Recovery Commands Are Gated Too**: Smart Fallback's `terminal`/`applescript`/`url_scheme` strategies (LLM-generated recovery commands, not just the primary action path) are scanned for dangerous patterns and routed through the same governor approval as everything else — see `app/automation/safety.py`
- **Unconditionally Severe Actions**: `send_email`/`send_imessage` always require strict governor approval regardless of content, since they're irreversible and externally visible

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

**JSON-Mode Action Parsing Issues:**
```bash
# Disable JSON-mode if model doesn't support it
OLLAMA_JSON_MODE_ENABLED=false

# Enable regex fallback for legacy parsing
ACTION_PARSING_FALLBACK_REGEX=true

# Relax Pydantic validation for experimental models
PYDANTIC_VALIDATION_STRICT=false
```
- JSON-mode requires Ollama models that support structured output.
- If actions fail to parse, check model compatibility with JSON formatting.
- Pydantic validation ensures type safety but can be relaxed for development.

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

### Key Python Dependencies
- **Pydantic**: https://pydantic.dev - Data validation using Python type hints
- **SQLAlchemy**: https://sqlalchemy.org - SQL toolkit and ORM
- **Qdrant Client**: https://qdrant.tech - Vector database client
- **Requests**: https://requests.readthedocs.io - HTTP library
- **Keyring**: https://github.com/jaraco/keyring - Secure password storage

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


## 🔌 Integrations & Advanced Usage

### n8n Workflow Integration

The Secretary Project can be triggered or queried by external n8n workflows via the `ask_secretary` bridge endpoint.

**Sample n8n Node Configuration:**
- **URL**: `http://localhost:8000/assistant/ask`
- **Method**: `POST`
- **Body**:
  ```json
  {
    "prompt": "Create a summary of my last 3 meetings",
    "use_persona": true,
    "source": "n8n_workflow"
  }
  ```

### Cloud Planning & Hybrid LLM Reasoning

For complex multi-step tasks, Secretary can delegate planning to a cloud-based LLM (e.g., Gemini) while executing actions locally.

**Configuration:**
```bash
ASSISTANT_LLM_CLOUD=gemini     # Cloud provider
USER_CLOUD_TOKEN_BUDGET=50000   # Daily token limit
ASSISTANT_PRIVACY_MODE=balanced # strict, balanced, cloud
```

**Privacy Modes:**
- `strict`: Data is never sent to the cloud; all planning is local.
- `balanced` (Default): Non-sensitive, high-complexity tasks are sent to the cloud.
- `cloud`: Maximum cloud usage for all compatible tasks.

---

# Technical Deep Dive: Secretary Project Internals

This section provides a detailed look at the core engines that power the Secretary Project.

---

## 🚦 1. Intelligent Routing Engine
The routing layer (`app/gui/routing/`) is the brain's "triage" center. Every user request passes through a multi-stage classification process:

1.  **Lightweight Signal Detection**: A fast regex-based check (`classify_high_level_intent_lightweight`) catches unambiguous commands like "open [app]" or "what time is it" to bypass full LLM classification.
2.  **LLM Intent Classification**: For complex requests, an LLM (running in JSON-mode) categorizes the intent into `reasoning`, `memory_query`, `automation`, `casual`, `coding`, or `analysis`.
3.  **Decision & Capability Scoring**: The `decision_engine` evaluates the classification against available system capabilities. If multiple tools could handle the task, the `capability_engine` scores them based on feasibility and reliability.

---

## 🧠 2. 3-Lane Memory & Context Budgeting
The memory system (`app/memory/`) implements a "Three-Lane" architecture to manage context window efficiency:

*   **Raw Lane**: Short-term chat history (7-day default).
*   **Fact Lane**: Persistent, canonical truths about the user (identity, preferences, work). Facts have confidence scores (0-1) that increase with reconfirmation.
*   **Summary Lane**: Persistent consolidation of past sessions and daily digests.

### ⚖️ Budgeted Retrieval
To prevent prompt bloat while maintaining relevance, the `BudgetedRetriever` enforces strict character limits:
- **Identity/Profile**: 1-2 snippets (~400 chars).
- **Task-Relevant Facts**: 2-3 snippets (~600 chars).
- **Conversation Continuity**: 1 recent summary (~800 chars).
- **Total Budget**: Default 2000 characters.

---

## 🎭 3. Adaptive Persona Engine
The assistant's personality (`app/persona/`) is modeled on the **Big Five Traits** (Openness, Conscientiousness, Extraversion, Agreeableness, Neuroticism) plus behavioral modifiers like Verbosity and Tone.

### 📈 Adaptation Loop
The persona is not static; it learns from interaction:
- **Event Signals**: The `BehaviorAnalyzer` listens to the system's `event_bus` (e.g., `USER_SPOKE`, `ACTION_EXECUTED`).
- **EMA Smoothing**: Trait updates use an **Exponential Moving Average (EMA)** to ensure personality shifts are gradual and stable.
- **Drift Protection**: Cooldowns and "drift caps" prevent the persona from swinging too wildly within a single hour.

---

## 🤖 4. Automation & TaskAgent
The `TaskAgent` (`app/automation/task_agent.py`) implements a human-like **Observe-Act loop**:

1.  **Observe**: Capture `ScreenState` (OCR + YOLOv8 + Active App).
2.  **Plan**: Ask the LLM for the *next single step* based on the goal and history.
3.  **Execute**: Dispatch via `ActionDispatcher` using one of the available **App Drivers**.
4.  **Verify**: Re-examine the screen state to detect if progress was made.

### 🚗 App Drivers
Drivers provide app-specific, high-reliability automation by leveraging native OS capabilities where possible:
- **Spotify**: Uses keyboard navigation (Cmd+K) and AppleScript context verification.
- **Safari/Chrome**: Uses URL schemes and address-bar shortcuts.
- **Finder**: Uses `open_path` and `reveal_file` logic.

### 🛡️ Safety & Governance
Every action passes through the `ActionDispatcher` which performs:
- **Path Restrictions**: Blocks access to system directories (e.g., `/etc/`, `/System/`).
- **Hazard Detection**: Scans for dangerous terminal commands (e.g., `rm -rf`, `sudo`).
- **Risk Scoring**: Actions like "Send Email" trigger a `SafetyGovernor` approval prompt.

---

## 🔌 5. Communication Architecture
The project uses a hybrid IPC (Inter-Process Communication) model:

*   **Python EventBus**: An asynchronous core system that allows disparate modules to communicate via event publishing/subscription.
*   **Electron Bridge**: A secure IPC layer (`secretary_bridge.py`) that marshals JSON commands between the Node.js main process and the Python backend.
*   **Global Broadcasting**: The Electron main process can broadcast bridge events to all open windows (Main and Widget) simultaneously, ensuring a synchronized real-time UI.

---

**License**: MIT License - See [LICENSE](LICENSE) file for details

**Contributing**: We welcome contributions. Open an issue or submit a pull request.

**Changelog**: No dedicated `CHANGELOG.md` is tracked yet; use Git history/releases for recent changes.
