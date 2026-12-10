---
name: run-tests
description: Runs the current project's automated test suite and evaluations, then reports the results. Does NOT refactor or fix any failures unless explicitly asked.
---

# Run Tests & Evaluations

This skill discovers and runs the full automated test suite (and any evaluation suite) for the current project, then reports the results clearly.

## Steps

1. **Detect the project's test runner** from the repository root (`pyproject.toml`, `Makefile`, etc.):
   - Python (`uv` / `pytest`): `uv run pytest tests/unit tests/integration/test_workflow_e2e.py tests/integration/test_agent.py`
   - Also check for an evaluation command if configured (e.g., `agents-cli eval run` or `tests/eval/`).

2. **Execute the tests and evaluations** from the project root and capture full pass/fail counts and failure output.

3. **Report results** — Summarize:
   - Total test suites and individual tests passed/failed
   - Any specific test failure messages (assertion mismatches, tracebacks, errors)
   - Evaluation pass/fail status (if applicable)
   - **Do NOT refactor or fix anything.** Only report the results and wait for the user to explicitly request fixes.
