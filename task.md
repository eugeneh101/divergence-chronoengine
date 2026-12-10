# Divergence ChronoEngine — Task Checklist

## Phase 1 — Local Core Engine & Bare-Bones UI (Zero GCP)
- [x] Scaffold ADK 2.x Python project (`agents-cli` `adk_python`, Python 3.14 + `uv`)
- [x] Implement ADK 2.x Graph `Workflow` (`NewsResearchAgent` → Python curation → 4× parallel `SeedWriter`/`BranchWriter`/`FinaleWriter`)
- [x] Implement Pydantic v2 schemas (`app/schemas.py`) and documented tools (`app/tools.py`)
- [x] Configure externalized `.env` settings (`DEFAULT_NUM_ACTS`, `MODEL`, `GENRES`, `MAX_GAMES_PER_MINUTE`, `MAX_CHOOSE_TURNS_PER_MINUTE`, auto-routing between `GEMINI_API_KEY` and `gcloud` ADC)
- [x] Implement pure in-memory session/memory services (`app/app_utils/services.py`)
- [x] Implement runner-wide `SafetyAndGuardrailsPlugin` (prompt-injection blocking, Regex PII redaction) and `DivergenceObservabilityPlugin` (JSON intent-vs-outcome logging)
- [x] Build bare-bones HTML/JS UI (`app/static/index.html`) with Enter-to-start, `"Show real news inspiration"` toggle switch, sticky SSE progress bar, instant chapter reveal, and **Download Full Story (.txt)**
- [x] Verify offline `pytest` suite (`23 passed`), live `GEMINI_API_KEY` `start` turn, and golden evals (`agents-cli eval run`)
- [ ] Run initial `git commit` & push to `origin` (keeping `.env` / `GEMINI_API_KEY` untracked)

## Phase 2 — Lean GCP Launch
- [ ] Add Cloud Run deployment target + lean Terraform (`deployment/terraform/single-project/`)
- [ ] Store runtime secrets in GCP Secret Manager with least-privilege per-secret IAM
- [ ] Enable Cloud Trace (`otel_to_cloud=True`) and optional Cloud DLP PII redaction
- [ ] Add lightweight CI check (`pytest`, `terraform validate`, evals)

## Phase 3 — UI Polish & Visual Upgrades
- [ ] Draft `phase3_ui_plan.md` once UI design direction is chosen
- [ ] Upgrade frontend layout, typography, cards, animations, and Genre Trail badges
- [ ] *(Optional)* Add generated illustrations per genre headline card

## Phase 4 & Backlog Ideas
- [ ] `ContinuityCritic` revision loop (`FinaleWriter ↔ ContinuityCritic`) for automated open-loop verification
- [ ] Chronicle archiving (`archive_story_chronicle` / `clear_story_chronicle` w/ ADK HITL confirmation), Saved Chronicles UI, and Archive/Clear buttons
- [ ] Previous stories collection & browser-refresh survival (`localStorage` + `/api/game/state/{session_id}`)
- [ ] Time-travel branch rewind (`runner.rewind_async`)
- [ ] Saved alternative concepts: *Live-News Crisis War Room*, *Genre-Bending Heist Planner*
