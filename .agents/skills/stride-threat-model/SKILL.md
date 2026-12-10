---
name: stride-threat-model
description: Perform a systematic STRIDE (Spoofing, Tampering, Repudiation, Information Disclosure, Denial of Service, Elevation of Privilege) threat modeling assessment of the current project's real codebase and architecture, and write the result to threat_model.md at the workspace root. Trigger on /stride-threat-model.
---

# STRIDE threat model

A point-in-time security assessment of this project, structured around the six STRIDE categories, written to a single report file. Each run regenerates the report fresh from the current code — it is not a running log, so overwrite `threat_model.md` entirely rather than appending or diffing against a prior run.

## 1. Establish the architecture under review

Read the project's real sources of truth before writing anything: its architecture/spec docs, README, agent or contributor guides, and the actual code — every HTTP route, every external API call, every place a secret or user-supplied value moves across a trust boundary. Don't build the model from the spec alone; cross-check every security-relevant claim (auth, input validation, secret handling, external calls, timeouts) against the code that actually runs, the same way `sync-specs` cross-checks docs against reality. A threat model built from stale docs is worse than useless — it's false confidence.

## 2. Enumerate assets and trust boundaries

Before applying STRIDE, write down (for your own use, not necessarily verbatim in the report):

- **Assets worth protecting**: API keys and other secrets, user-supplied input, data from external APIs, anything persisted to disk or a database, the deployed endpoints themselves.
- **Trust boundaries**: every place control passes from one party to another — browser to server, server to third-party API, process to filesystem, build time to run time. A boundary the code never actually crosses (e.g., no database exists) is out of scope — don't invent findings for infrastructure the project doesn't have.
- **Entry points**: every HTTP route, CLI flag, and file the code reads at startup or per-request.

## 3. Apply STRIDE per component, not as one generic pass

Walk each major component/data flow through all six categories, but only record a finding where the category is actually meaningful for that component — a stateless read-only endpoint typically has no real "Repudiation" story, and forcing an entry for every cell of a mental category-by-component grid produces noise, not signal. Concrete over generic: name the exact route, parameter, and missing check (e.g. "`POST /login` accepts an arbitrary `username` string with no length cap") rather than writing "input validation should be reviewed."

- **Spoofing** — can an actor convincingly act as someone/something they are not (a user, a service, an API response)?
- **Tampering** — can data or code be modified in transit or at rest in a way that isn't detected?
- **Repudiation** — can an actor perform an action and later credibly deny it, for lack of any record?
- **Information Disclosure** — can something confidential (keys, internal errors, other users' data) leak to a party who shouldn't see it?
- **Denial of Service** — can an actor degrade or exhaust availability (cost, compute, rate limits, an unbounded loop or payload)?
- **Elevation of Privilege** — can an actor do something the system's design says they shouldn't be able to do?

## 4. Rate severity honestly — don't inflate or flatten

Score realistic likelihood × impact **for this specific project**, not for a generic worst-case system. A hobby project with no accounts, no payments, and no PII beyond what a user voluntarily types is not automatically a 🔴 shop just because a category has a theoretical finding. Conversely, don't wave away something that would genuinely cost the owner money (e.g., unmetered calls to a paid API) just because the project is small.

- 🟢 **Low** — theoretical, or requires an already-compromised boundary, or the blast radius is negligible.
- 🟡 **Moderate** — plausible, but low-impact or already partly mitigated.
- 🟠 **Elevated** — plausible *and* impactful; worth fixing, not on fire.
- 🔴 **High** — realistically exploitable *and* meaningfully damaging (real cost, real data exposure, real outage).

Give the category-level emoji as the worst of its individual findings, not an average — one 🔴 finding makes the category 🔴 even if three others are 🟢.

## 5. Write `threat_model.md` at the workspace root

Overwrite the file with this shape. Fill every section with real findings from steps 1–4 — never ship placeholder or templated prose.

```markdown
# STRIDE Threat Model — <Project Name>

**Assessed on:** <date>
**Scope:** <one line: what was reviewed and its version/commit if known>
**Overall posture:** <worst category emoji> <one sentence>

## Summary

| STRIDE Category | Level | One-line verdict |
|---|---|---|
| 🟢/🟡/🟠/🔴 Spoofing | | |
| 🟢/🟡/🟠/🔴 Tampering | | |
| 🟢/🟡/🟠/🔴 Repudiation | | |
| 🟢/🟡/🟠/🔴 Information Disclosure | | |
| 🟢/🟡/🟠/🔴 Denial of Service | | |
| 🟢/🟡/🟠/🔴 Elevation of Privilege | | |

## Architecture snapshot

<factual, brief: components, trust boundaries, external dependencies, where
state lives — enough for the findings below to make sense without re-reading
the codebase>

## Findings by category

### 🟢/🟡/🟠/🔴 Spoofing
<one subsection per concrete finding: where, why it matters, recommendation.
"No findings beyond accepted risk" is a legitimate, complete entry.>

### 🟢/🟡/🟠/🔴 Tampering
...

### 🟢/🟡/🟠/🔴 Repudiation
...

### 🟢/🟡/🟠/🔴 Information Disclosure
...

### 🟢/🟡/🟠/🔴 Denial of Service
...

### 🟢/🟡/🟠/🔴 Elevation of Privilege
...

## Recommended next steps

<prioritized list — highest severity and lowest effort first>
```

## 6. Verify before writing

- Every concrete claim (a route exists, a header isn't validated, a call has no timeout, a dependency is at a given version) must be checked against the real file, not inferred from the spec or from general framework knowledge. Grep or read the file in question.
- Never quote actual secret values, even redacted-looking ones, in the report — describe the handling mechanism, not the secret.
- Don't fabricate version-specific CVEs for a dependency without confirming the installed version is actually affected.

## 7. Report

Tell the user the file path, the overall posture emoji, and a count of findings per severity. Don't reproduce the full document inline — the report file is the deliverable.
