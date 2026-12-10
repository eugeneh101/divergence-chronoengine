# Divergence ChronoEngine

A `<3 minute` forward-only interactive choose-your-own-adventure web game powered by **Google ADK 2.x**. Each playthrough pulls live trending real-world news via ADK's `google_search`, spins 4 fictionalized story seeds across random genres in parallel, lets you steer the story across genre-bouncing acts, and concludes with a 100% closed-loop ending.

## Architecture Highlights (Phase 1 — Local, Zero GCP Required)

- **ADK 2.x Graph `Workflow` (`app/agent.py`):** Deterministic turn routing, isolated `NewsResearchAgent` (`google_search`), deterministic Python curation with `fetch_curated_fallback_trends`, and 4-way parallel `SeedWriter`, `BranchWriter`, & `FinaleWriter` workers.
- **Tool & Interface Design (`app/tools.py`, `app/schemas.py`):** Strict Pydantic v2 I/O schemas, comprehensive tool docstrings, and structured `ToolErrorResponse` dicts with actionable `recovery_action` guidance.
- **Context & Isolation (`app/app_utils/services.py`, `app/story_logic.py`):** Static constitutions (`static_instruction` enforcing a 5th-grade reading level), `StoryBible` & `OpenLoopsLedger`, and pure in-memory sessions (`InMemorySessionService`) keeping every playthrough isolated.
- **Guardrails (`app/plugins.py`):** Runner-wide `SafetyAndGuardrailsPlugin` (session-poisoning defense, prompt-injection blocking, PII scrubbing, output checks).
- **Observability (`app/logging_config.py`, `app/plugins.py`, `app/pii_redactor.py`):** Structured JSON logging (`JsonLogFormatter`), `DivergenceObservabilityPlugin` capturing pre-tool **intent** vs. post-tool **outcome** and token usage, OpenTelemetry trace correlation, and two-stage Regex (+ optional Phase 2 Cloud DLP) PII redaction.

## Agent Workflow

```mermaid
flowchart TD
    Start(["Player Turn"]) --> Router["parse_and_route_turn"]

    Router -->|"action = start"| Research["NewsResearchAgent<br/>(google_search: 4 news summaries)"]
    Research --> Curate["sample_seed_prompts<br/>(validate & pair 4 genres)"]
    Curate --> Seed["SeedWriter x4 Parallel<br/>(Act 1 stories + headlines)"]
    Seed --> EmitSeed["emit_seed_choices"]

    Router -->|"choose (Acts 2..N-1)"| Branch["BranchWriter x4 Parallel<br/>(genre twists + headlines)"]
    Branch --> EmitNext["emit_next_choices"]

    Router -->|"choose (before Finale)"| Finale["FinaleWriter x4 Parallel<br/>(closed-loop endings)"]
    Finale --> EmitNext

    Router -->|"choose (final headline)"| Complete["reveal_completed_story<br/>(full story + epilogue)"]
    Router -->|"action = status"| Status["emit_status"]
```

## Project Structure

```text
divergence-chronoengine/
├── .agents-cli-spec.md        # Approved design specification & 3-phase roadmap
├── AGENTS.md                  # Coding standards, ADK conventions & agent guide
├── task.md                    # Lightweight phase & backlog checklist
├── .env.example               # Local zero-GCP (GEMINI_API_KEY) & model/genre config
├── app/
│   ├── agent.py               # ADK 2.x Graph Workflow & App wiring
│   ├── config.py              # Environment-driven settings loader
│   ├── schemas.py             # Strict Pydantic v2 schemas (Developer API compatible)
│   ├── story_logic.py         # Configurable num_acts (3–5) & StoryBible invariants
│   ├── tools.py               # Documented ADK tools with guided recovery_action
│   ├── plugins.py             # SafetyAndGuardrailsPlugin & DivergenceObservabilityPlugin
│   ├── pii_redactor.py        # Regex + optional Google Cloud DLP PII scrubber
│   ├── logging_config.py      # Structured JSON log formatter w/ OTel trace IDs
│   ├── fallback_trends.json   # Curated evergreen fallback news seeds
│   ├── fast_api_app.py        # FastAPI backend (ADK + A2A + Game API + bare-bones UI)
│   ├── static/index.html      # Phase 1 bare-bones click-a-headline web UI + .txt download
│   └── app_utils/             # Shared in-memory session/memory/artifact services & A2A
└── tests/
    ├── unit/                  # Deterministic unit tests (story logic, tools, PII, plugins)
    ├── integration/           # Full Workflow E2E (3- & 4-act, HITL, guardrails, FastAPI)
    └── eval/                  # Golden eval dataset & local LLM-judge / code metrics
```

## Quick Start (Phase 1 Local Play — Zero GCP Needed)

1. **Configure `.env`** for Google AI Studio (zero GCP needed):
   ```bash
   cp .env.example .env
   # Edit .env and paste your GEMINI_API_KEY
   ```
   *(If you leave `GEMINI_API_KEY` commented out, the app automatically uses your authenticated `gcloud` ADC.)*

2. **Install dependencies (Python 3.14):**
   ```bash
   uv sync --all-groups
   ```

3. **Run the bare-bones game UI locally (with hot reload):**
   ```bash
   uv run uvicorn app.fast_api_app:app --host 127.0.0.1 --port 8000 --reload --reload-dir app
   ```
   Then open **http://127.0.0.1:8000/** in your browser!
   *(ADK's built-in developer UI also remains available at http://127.0.0.1:8000/dev-ui.)*

## Testing & Evaluation Commands

| Command | Description |
| --- | --- |
| `uv run pytest tests/unit tests/integration/test_workflow_e2e.py tests/integration/test_agent.py -v` | Run fast offline unit & full-workflow integration tests |
| `agents-cli run '{"action": "start", "num_acts": 3}'` | Live CLI smoke test starting a 3-act game |
| `agents-cli eval run` | Run the golden eval dataset with code + local LLM-judge thresholds |
| `agents-cli playground` | Launch ADK's local developer playground |

## Roadmap

- **Phase 1 (Current):** Local core ADK engine + bare-bones HTML/JS UI (zero GCP).
- **Phase 2:** Lean Cloud Run deployment with Terraform, GCP Secret Manager, Cloud Trace, optional Cloud DLP, and lightweight CI.
- **Phase 3:** Polished UI & optional multimedia upgrades.
