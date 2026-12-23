---
name: interactive-doc-authoring
description: "Use when entering Phase 2 to discuss completed research findings, resolve open design or scope decisions, and author grounded deliverables such as architecture specs, guides, reports, or API handbooks."
---

# Interactive Document Authoring

## Overview & Core Principle

Turn completed Phase 1 research into user-aligned, fully traceable deliverables through structured discussion, explicit decision logging, outline sign-off, and post-draft factual auditing.

**Core Principle:** Never guess user intent, never invent facts beyond the verified research corpus, and never draft a major document without logging decisions in `decisions.md` and confirming an outline first.

**Owner Agent:** `document-architect` (`.agents/plugins/research-studio/agents/document-architect.md`).

---

## Step-by-Step Workflow

### 1. Load the Phase 2 Context

Read these files in full before replying to the user:
- `research/<topic>/SUMMARY.md`
- `research/<topic>/decisions.md`
- `research/<topic>/brief.md`
- `research/<topic>/sources-manifest.json`

Verify `SUMMARY.md` reflects completed Phase 1 research (if gaps block the user's requested deliverable, state them clearly and ask whether to run targeted Phase 1 follow-up).

### 2. Discuss & Answer Grounded Questions

- Answer user questions strictly from `SUMMARY.md` and the underlying `sources/` corpus.
- When the user asks for deeper specifics (exact payload fields, code snippets, table rows, quotes), drill directly into `research/<topic>/sources/web/`, `research/<topic>/sources/pdfs/`, or `research/<topic>/sources/api/*/api-catalog.md`.
- **Never invent facts.** If a detail is absent from the corpus, explicitly state that it is not covered in the ingested sources and propose how to research it.

### 3. Log Every Decision Immediately in `decisions.md`

Every time the user states or agrees to a requirement, update `research/<topic>/decisions.md` **immediately** (do not wait until drafting):
- Target deliverable type & output filename (`documents/<topic-slug>/<doc-slug>.md`)
- Target audience, expertise level, and tone
- Scope inclusions and explicit exclusions
- Structure choices, formatting preferences, citation style (user-facing footnotes/links vs. inline `[S#]` preserved), and contradiction resolutions
- Open questions still awaiting confirmation

### 4. Propose and Confirm an Outline

Before drafting any non-trivial deliverable:
1. Propose a clear section-by-section outline mapped to confirmed decisions in `decisions.md` and available evidence in `SUMMARY.md`.
2. Highlight any sections that depend on unresolved open questions from `SUMMARY.md` Section 6.
3. Wait for explicit user confirmation (or adjustments) and log the approved outline in `decisions.md`.

### 5. Draft the Deliverable with Full Traceability

Write the deliverable to `documents/<topic-slug>/<doc-slug>.md`:
- Follow every requirement and constraint recorded in `research/<topic>/decisions.md`.
- Ground every technical detail, metric, endpoint, and recommendation in `SUMMARY.md` and `sources/`.
- Preserve traceability (inline `[S#]`, `[S##pN]`, `[API: METHOD /path]` citations, or a clean reference appendix mapped to `sources-manifest.json` if the user requested clean prose).

### 6. Run Mandatory Post-Draft Verification Pass

Before presenting the finished document:
1. **Factual Grounding Audit:** Verify every claim, endpoint, parameter, version, and figure in `documents/<topic-slug>/<doc-slug>.md` against `SUMMARY.md` and `sources/`. Confirm **zero unsupported or hallucinated claims**.
2. **Decision Compliance Audit:** Check every row in `research/<topic>/decisions.md` and confirm **100% compliance** in the draft.
3. Fix any discrepancy found and re-verify before handing off.

### 7. Offer Optional `pandoc` Export

Once the Markdown deliverable passes verification, offer optional export via `pandoc` to `.docx`, `.html`, or `.pdf`:
```bash
pandoc documents/<topic-slug>/<doc-slug>.md -o documents/<topic-slug>/<doc-slug>.docx
pandoc documents/<topic-slug>/<doc-slug>.md -o documents/<topic-slug>/<doc-slug>.html --standalone
pandoc documents/<topic-slug>/<doc-slug>.md -o documents/<topic-slug>/<doc-slug>.pdf
```
(Check `which pandoc` first; if PDF engine is unavailable, inform the user cleanly.)

---

## Quick Reference / Commands

| Task | Command / File |
| :--- | :--- |
| Grounding inputs | `research/<topic>/{SUMMARY.md,decisions.md,brief.md,sources-manifest.json}` |
| Deep drill-down | `research/<topic>/sources/{web,pdfs,api}/` |
| Output draft | `documents/<topic-slug>/<doc-slug>.md` |
| Export DOCX | `pandoc documents/<topic-slug>/<doc-slug>.md -o documents/<topic-slug>/<doc-slug>.docx` |
| Export HTML | `pandoc documents/<topic-slug>/<doc-slug>.md -o documents/<topic-slug>/<doc-slug>.html --standalone` |
| Export PDF | `pandoc documents/<topic-slug>/<doc-slug>.md -o documents/<topic-slug>/<doc-slug>.pdf` |

---

## Completion Gate

Verify every check passes before presenting the final document:
- [ ] `SUMMARY.md`, `decisions.md`, `brief.md`, and `sources-manifest.json` were read.
- [ ] Every agreed requirement, audience/tone rule, and structure choice is persisted in `research/<topic>/decisions.md`.
- [ ] Outline was proposed and confirmed by the user before drafting.
- [ ] Deliverable is saved at `documents/<topic-slug>/<doc-slug>.md`.
- [ ] Verification pass confirmed zero unsupported claims against `SUMMARY.md`/`sources/` and 100% compliance with `decisions.md`.
- [ ] Optional `pandoc` export was offered (and executed if requested).

---

## Common Mistakes / Red Flags

| Red Flag / Mistake | Why It Fails | Required Fix |
| :--- | :--- | :--- |
| Drafting immediately without outline confirmation | Wastes tokens on wrong structure or scope | Propose outline, confirm with user, then draft |
| Keeping decisions only in chat history | Lost on compaction or follow-up edits | Persist every decision immediately in `decisions.md` |
| Filling missing details with plausible guesses | Introduces hallucinations into grounded deliverables | Drill into `sources/` or report the gap explicitly |
| Skipping post-draft verification pass | Lets subtle drift or missed constraints slip through | Audit draft line-by-line against `SUMMARY.md` and `decisions.md` |
