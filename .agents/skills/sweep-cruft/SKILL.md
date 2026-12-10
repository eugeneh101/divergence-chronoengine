---
name: sweep-cruft
description: Sweep an entire repository for cruft left behind by recent changes — dead code, unused exports/imports, orphaned files, code paths superseded by a later change, redundant/duplicated helpers, and over-abstraction that lost its justification once a change narrowed scope — and remove what's confirmed unused, while leaving deliberately-deferred or in-progress scaffolding untouched. Trigger after a batch of changes lands, or on requests like "we made a lot of changes, look for refactoring opportunities," "clean up dead code," "we don't need to leave cruft or scrap code," "is anything unused after these changes," or any general post-refactor cleanup ask, in any project. Distinct from a single-file refactor request (this is whole-repo, not one user-specified piece of code) and from doc-sync work (this targets code-level redundancy, not documentation drift) — flag either as follow-up work rather than doing it here.
---

# Sweep cruft: remove what recent changes left behind

A batch of changes almost always leaves something behind. This skill finds that leftover material across an entire repository and removes what's genuinely unused, without touching scaffolding the project is deliberately keeping around for planned or in-progress work.

## 1. Scope the sweep

Default to the whole repository, excluding dependency/build/VCS directories appropriate to the stack present (`node_modules/`, `.venv/`/`venv/`, `__pycache__/`, `.git/`, `dist/`, `build/`, `target/`, `vendor/`, `.next/`, lockfiles, and similar — detect from what's actually in the repo rather than assuming a stack). If the user's request already scopes it down to a directory or file, honor that instead of the whole repo.

Check the size of what you're about to sweep (e.g. `git ls-files` minus the excluded paths). If it's on the order of a few hundred real source files or more, ask which parts to scope to before proceeding — a sweep that large is expensive and worth confirming. Below that, just run.

## 2. Build a deliberately-unused allowlist before scanning

Look for the project's own spec, design doc, roadmap, or README section that calls out deferred, planned, or explicitly out-of-scope work (common names: `SPEC.md`, `DESIGN.md`, `ROADMAP.md`, a "Non-goals" or "Future work" section in `README.md`). If one exists, read it. Also grep the source tree for markers like `deferred`, `not yet implemented`, `stretch goal`, `future`, `TODO(later)`, or similar. Build a working list of files, symbols, and code paths this produces. This list is what separates cruft from intentional scaffolding for the rest of the sweep — treat it as required due diligence, but don't invent a deferred-work doc if the project has none; in that case rely on the do-not-flag list in step 3 alone. Re-derive this fresh each run rather than trusting a previous run's memory of it.

Also check for the project's own contributor/agent conventions doc if one exists (`CONTRIBUTING.md`, `AGENTS.md`, `CLAUDE.md`, or similar) for stated coding conventions — style rules, formatter order, patterns the project explicitly prefers — so cleanup stays consistent with what the project already asks for.

## 3. Scan for candidates across four lenses

Work through the whole scope from step 1 in a single inline pass, checking each file against all four lenses below. Don't fan out to subagents for this — a repo-wide sweep is well within reach of a single careful pass, and splitting it up risks missing cross-file connections (a helper defined in one file, dead everywhere else) that only show up when the whole tree is held in view together.

- **Dead code & unused imports/exports** — functions, classes, components, routes, CLI flags, or config keys with zero real callers; imports or exports nothing uses.
- **Orphaned/superseded files** — whole files no longer imported, routed to, or referenced anywhere: an old module left behind after a rename or move, a component replaced by a newer one, a script whose only caller was deleted, a stale fixture or fixture directory.
- **Redundant/duplicate helpers** — near-identical logic implemented twice, most often because a recent change introduced a proper helper without removing the inline version it was meant to replace.
- **Over-abstraction & unnecessary indirection** — flexibility, parameters, or dispatch logic that existed for multiple cases where callers only use one; a dispatch table for 2–3 fixed cases that reads clearer as plain `if/elif`; or a wrapper function forwarding to a single call. Test: does any real caller actually vary this, checked by grepping every call site, not assumed?
- **Hand-rolled stdlib replacements & stale comments** — bespoke helpers reimplementing something the stdlib or an installed dependency already provides, or stale comments/docstrings describing removed or never-built behavior (fix or delete them in the same pass as the code they describe).

Apply an explicit do-not-flag list while scanning: correctness bugs (that's a bug-hunting review's job, not this one), pure style nitpicks a configured formatter/linter already normalizes, genuine complexity the underlying problem requires (state machines, concurrency, real algorithms), anything matching the step 2 allowlist, test code's usual extra latitude for repetition and mocking versus source code, and anything whose removal would change behavior without a confirmed zero-callers grep behind it. Every finding must carry the file, line range, a one-line reason, and the specific check that proves it's unused — "looks unused" is not enough, "confirmed unused by grep/routing/import-graph" is the bar.

## 4. Reconcile findings

Re-check every candidate against the step 2 allowlist once more before acting on it. Bucket each finding into:

- **Apply now** — pure, confirmed-dead, no behavior change.
- **Flag for a closer manual look** — still called by something real, but over-abstracted or overly generic now that scope has narrowed. Whether to simplify it is a taste/judgment call worth a dedicated pass, not something to force through here — name the candidate and why, don't refactor it in this sweep.
- **Flag for a human decision** — ambiguous: could be deferred scaffolding the allowlist missed, could change behavior, could contradict a claim in the project's own docs.
- **Skip** — false positive or genuinely out of scope; note why rather than silently dropping it.

Stay strictly to removing and simplifying what's now unused. Do not rename for style, restructure, or introduce new abstractions while you're in this code — that's a different task even when the temptation is right there. If removing something would also invalidate a claim the project's docs make, don't silently edit both — flag it and note that the docs likely need a follow-up pass.

## 5. Apply the "Apply now" bucket

Make these edits directly in the working tree — delete the file, the function, the import, the dead branch. Don't produce patch files or ask for confirmation per-item when the repo is under version control, since every change here is one `git diff`/`git checkout` away from reversible, and the "Flag" buckets already carry anything that needs a human's judgment before it's touched. If the repo is not under version control, say so and be more conservative — prefer flagging over auto-applying when there's no safety net.

## 6. Verify nothing broke

Discover the project's actual toolchain rather than assuming one — check for a `package.json` (`scripts` block), `pyproject.toml`/`setup.cfg`, a `Makefile`, or CI workflow files (e.g. `.github/workflows/*.yml`) for the commands the project itself already uses to lint, format, and test. Then, in order:

- Run the project's configured formatter(s)/linter(s) if any are set up (e.g. isort/black for Python, prettier/eslint for JS/TS, gofmt, rustfmt).
- Run the project's test suite using whatever command it documents (a `test` script, a `pytest`/`go test`/`cargo test` invocation, a CI step) — prefer a fast/offline subset if the project distinguishes one, so this step stays cheap enough to run every time.
- Grep the whole repo for every name you removed or renamed, to confirm no dangling reference survived.
- Run a build/typecheck step if the project has one (e.g. `npm run build`, `tsc --noEmit`, `mypy`), since some ecosystems have no dedicated lint/typecheck script and a build is the closest available signal.
- If the project documents a manual smoke-test or example run command, attempt it if the environment/credentials allow; if not, say so plainly rather than omitting any mention of it.

If nothing discoverable exists for a given check (no test framework, no formatter config), say so explicitly rather than guessing a command that doesn't exist for this project.

## 7. Report

Summarize by bucket: Removed, Flagged for a closer look, Flagged for a human decision, Skipped, and Already clean (a legitimate, complete result). Give a one-line pass/fail for each verification command actually run in step 6, and note any check that was skipped and why. Don't reproduce full diffs unless asked — the repo's own history is the durable record, not a separate report file.
