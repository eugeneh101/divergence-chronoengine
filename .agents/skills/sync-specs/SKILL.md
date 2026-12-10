---
name: sync-specs
description: Analyzes recent code changes and updates the project's spec, design, architecture, and roadmap markdown files so documentation stays synchronized with the implementation.
---

# Sync Specs Skill

When the user asks to "sync specs" or "update the documentation to match the code" (or runs `/sync-specs`), follow these steps:

## 1. Analyze Recent Code Changes
- Inspect `git status` and `git diff` (or recent commits) to see what features, APIs, config, or architectural changes were implemented recently.

## 2. Discover & Review Current Documentation
- Locate the project's specification and planning docs (e.g., `.agents-cli-spec.md`, `AGENTS.md`, `README.md`, `docs/*.md`, `design.md`, `spec.md`, `implementation_plan.md`, `task.md`).
- Read the relevant files to see what is documented today.

## 3. Identify Discrepancies
- Compare the actual code implementation against the rules, architecture, endpoints, config, and roadmap in the docs.
- Note any new features, renamed symbols/paths, or completed/deferred phases.

## 4. Update the Documentation
- Edit the relevant markdown files so they accurately reflect the current implementation and phase/backlog status.

## 5. Summarize Changes
- Provide a clear bulleted summary of exactly which documentation files and sections were updated.
