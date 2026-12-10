# STRIDE Threat Model — Divergence ChronoEngine

**Assessed on:** 2026-12-09
**Scope:** `Divergence ChronoEngine` v0.1.0 (`app/`, `pyproject.toml`, `.env.example`, `Dockerfile` — local Phase 1, no git commits yet)
**Overall posture:** 🟡 Moderate — intentionally public game with `MAX_GAMES_PER_MINUTE=10`, `MAX_CHOOSE_TURNS_PER_MINUTE=10`, and `optional_story_seed` length caps; remaining risks are `fallback_catalog_path` state override, regex injection bypasses, and unauthenticated `/dev-ui` if exposed beyond localhost.

## Summary

| STRIDE Category | Level | One-line verdict |
|---|---|---|
| 🟢 Spoofing | Low | No login or identity boundary exists by design; the game is intentionally open to anyone. |
| 🟡 Tampering | Moderate | `optional_story_seed` is capped (`max_length=200`), though regex injection filters and `fallback_catalog_path` state overrides remain. |
| 🟢 Repudiation | Low | Local in-memory game with structured JSON tool-intent/outcome logs (`tool_intent`, `tool_outcome`, `workflow_turn_routed`). |
| 🟢 Information Disclosure | Low | Stories are intentionally public/global; `PiiRedactor` scrubs PII and tool errors suppress raw tracebacks. |
| 🟢 Denial of Service | Low | Both `start` and `choose` turns (on `/api/game/turn` and `/api/game/turn/stream`) are capped at `10/min`; growing RAM is accepted risk. |
| 🟡 Elevation of Privilege | Moderate | ADK `web=True` (`/dev-ui`) and `/a2a/app` are exposed if bound beyond `127.0.0.1`. |

## Architecture snapshot

- **Server & Entry Points (`app/fast_api_app.py`, `app/app_utils/a2a.py`):** FastAPI app built with `get_fast_api_app(..., web=True)`, serving `app/static/index.html` at `/` and `/play`, game API routes (`/api/game/turn`, `/api/game/turn/stream`, `/api/game/preview/{session_id}/{option_id}`, `/api/game/state/{session_id}`), ADK `/dev-ui` routes, and A2A JSON-RPC routes under `/a2a/app`. `SlidingWindowRateLimiter` enforces `MAX_GAMES_PER_MINUTE=10` on `start` and `MAX_CHOOSE_TURNS_PER_MINUTE=10` on `choose`.
- **Agent Workflow (`app/agent.py`, `app/tools.py`):** ADK `Workflow` (`divergence_chronoengine`) running `NewsResearchAgent` (`google_search`, `gemini-4-hydrogen`), deterministic Python curation (`parse_research_topics`, `validate_and_curate_topics`, `fetch_curated_fallback_trends`), and 4-way parallel `SeedWriter`, `BranchWriter`, and `FinaleWriter` workers.
- **Guardrails & Observability (`app/plugins.py`, `app/pii_redactor.py`, `app/logging_config.py`):** Runner-wide `SafetyAndGuardrailsPlugin` (regex prompt-injection blocking + `PiiRedactor`) and `DivergenceObservabilityPlugin` (`JsonLogFormatter` to `stdout`).
- **State & Secrets (`app/app_utils/services.py`, `app/config.py`):** All sessions, memory, and artifacts live in process RAM (`InMemorySessionService`, `InMemoryMemoryService`, `InMemoryArtifactService`) with each game isolated—no database exists in Phase 1. `GEMINI_API_KEY` is loaded from `.env` (or `gcloud` ADC).

## Findings by category

### 🟢 Spoofing

No findings beyond accepted risk. There is no user login or identity boundary by design—the game is intentionally open to anyone, and `user_id` is simply a client-chosen label.

### 🟡 Tampering

#### Bypassable regex injection screening on `optional_story_seed`
- **Where:** `GameTurnApiRequest.optional_story_seed` (`app/fast_api_app.py`) and `_INJECTION_PATTERNS` (`app/plugins.py`).
- **Why it matters:** `optional_story_seed` is capped at `max_length=200`, but regex-based prompt-injection detection (`instruction_override`, `prompt_exfiltration`, `role_hijack`) can be bypassed by paraphrasing or encoding, though impact is partly mitigated by `static_instruction` separation and strict Pydantic `output_schema` enforcement.
- **Recommendation:** Continue treating `optional_story_seed` purely as untrusted data inside writer prompts.

#### Unvalidated `fallback_catalog_path` override in session state
- **Where:** `fetch_curated_fallback_trends` in `app/tools.py` (`tool_context.state["fallback_catalog_path"]`).
- **Why it matters:** Intended for unit tests, but if session state were ever externally writable, it could redirect JSON reads to arbitrary local files.
- **Recommendation:** Pass test catalog paths via a test-only dependency/parameter or restrict overrides to paths inside `app/`.

### 🟢 Repudiation

No findings beyond accepted risk for local single-player Phase 1. `DivergenceObservabilityPlugin` (`app/plugins.py`) logs structured JSON `tool_intent`, `tool_outcome`, `workflow_turn_routed`, and `model_usage` events with OpenTelemetry `trace_id`/`span_id`.

### 🟢 Information Disclosure

No findings beyond accepted risk. Stories are intentionally public and globally viewable by anyone (no login). `PiiRedactor` (`app/pii_redactor.py`) scrubs emails, SSNs, cards, phones, API keys, and IPs from logs and tool payloads, `DivergenceObservabilityPlugin.on_tool_error_callback` suppresses raw stack traces, and `.env` stays gitignored.

### 🟢 Denial of Service

No findings beyond accepted risk. Both `action == "start"` (`MAX_GAMES_PER_MINUTE=10`) and `action == "choose"` (`MAX_CHOOSE_TURNS_PER_MINUTE=10`) are enforced by `SlidingWindowRateLimiter` in `_prepare_turn_request` (`app/fast_api_app.py`, covering both `/api/game/turn` and `/api/game/turn/stream`, returning HTTP `429`), bounding parallel LLM fan-outs, and growing in-memory session RAM across long-lived server runs is accepted risk.

### 🟡 Elevation of Privilege

#### ADK developer UI (`web=True`) exposed beyond localhost
- **Where:** `get_fast_api_app(..., web=True)` (`/dev-ui`) and `attach_a2a_routes` (`/a2a/app`) in `app/fast_api_app.py`.
- **Why it matters:** `web=True` exposes ADK's developer/debug UI and session inspection endpoints if deployed publicly.
- **Recommendation:** Disable `web=True` (or gate `/dev-ui` and `/a2a/app` behind admin auth) before Phase 2 Cloud Run deployment.

## Recommended next steps

1. **Restrict `fallback_catalog_path` overrides** in `fetch_curated_fallback_trends` (`app/tools.py`) to paths inside `app/` or a test-only parameter. *(🟡 Moderate, low effort)*
2. **Disable `web=True` (`/dev-ui`) in production** before Phase 2 Cloud Run deployment. *(🟡 Moderate, medium effort)*
