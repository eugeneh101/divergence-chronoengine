---
name: isort-black
description: Format Python files by running isort first, then black — the standard ordering that avoids the two tools clobbering each other's work. Trigger on "/isort-black". Also flags unused imports for manual removal, since neither tool does that.
---

# isort, then black

Runs the two formatters in the order that avoids them clobbering each other's work: `isort` to organize imports, then `black` to format the code. Never run `black` before `isort` — `isort` can still reorder/reflow import blocks that `black` just formatted, undoing black's work on those lines. If the project's own docs (README, CONTRIBUTING.md, AGENTS.md, or similar) specify a different formatter order or config, follow that instead.

## 1. Determine the target files

- If the user named specific file(s) or a directory, use those.
- Otherwise, default to Python files with uncommitted changes: `git diff --name-only --diff-filter=ACMR HEAD -- '*.py'` plus any untracked `*.py` files from `git status --porcelain`.
- If nothing was named and there are no uncommitted `.py` changes, say so and stop — don't default to reformatting the whole repo, since that's a much bigger diff than the user likely wants.

## 2. Flag unused imports first

Neither `isort` nor `black` removes unused imports. Before formatting, scan each target file for imports that aren't referenced anywhere else in the file and remove them. Don't remove an import you're not sure is unused (e.g. re-exports, `__all__` entries, side-effect imports) — when in doubt, leave it and note it instead of guessing.

## 3. Run the formatters, in order

Prefer the project's own virtualenv interpreter if one exists (e.g. `.venv/bin/python`, `venv/bin/python`), falling back to `python`/`python3`. Run in default (non-`--quiet`) mode so each tool prints which files it touched, and capture that output:

```
<python> -m isort <targets>
<python> -m black <targets>
```

Run them as two separate commands, not chained speculatively — if `isort` fails (e.g. a syntax error in the file), don't run `black` against a half-processed file.

## 4. Report which files actually changed, from the tools' own output

Don't snapshot or diff files yourself — both tools already say which files they modified:

- **isort**: prints a `Fixing <path>` line for each file it changed; a file it left alone produces no line at all.
- **black**: prints a `reformatted <path>` line for each file it changed, plus a summary line (`N files reformatted, M files left unchanged`).

Read those lines from each command's output and report the union as the set of files this run actually changed — name each one, and say which tool(s) changed it if useful. If neither tool printed any changed-file lines, say so plainly — e.g. "isort and black made no changes; all N target files were already formatted."

Also note any unused imports removed in step 2, since those are a separate change from what the formatters themselves did.
