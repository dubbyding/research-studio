---
name: research-synthesis
description: "Use when Phase 1 source ingestion is complete for a research topic and raw notes across web pages, PDFs, and API specs must be compiled into a verified master SUMMARY.md."
---

# Research Synthesis

## Overview & Core Principle

Compile all Phase 1 research notes, source manifests, crawl audits, and API catalogs into one authoritative, contradiction-checked `research/<topic>/SUMMARY.md`.

**Core Principle:** Never synthesize from memory or draft before ingestion is complete. Verify every ingestion completion gate first, read every `notes/*.md` file and registry artifact directly, resolve or surface cross-source contradictions explicitly, and cite every single factual claim.

**Owner Agent:** `research-synthesizer` (`.agents/plugins/research-studio/agents/research-synthesizer.md`).

---

## Step-by-Step Workflow

### 1. Verify ALL Ingestion Completion Gates First

Before reading to synthesize, verify Phase 1 ingestion is genuinely complete:
1. **Web Crawl Gate:** Check `research/<topic>/crawl-state.json` (or run `python3 scripts/web_crawler.py status --state research/<topic>/crawl-state.json`):
   - Confirm `pending == 0` (`"complete": true`).
   - Confirm any `needs_js_rendering` URLs were rendered or explicitly documented as blocked.
2. **PDF Gate:** Confirm every entry in `crawl-state.json` `discovered_pdfs` and every PDF in `sources-manifest.json` has extracted `<stem>.md` + `<stem>.meta.json` and a corresponding `notes/pdf-<stem>.md` (with `low_text_pages` visually checked).
3. **API Spec Gate:** Confirm every entry in `crawl-state.json` `discovered_api_specs` and every API spec in `sources-manifest.json` has `sources/api/<stem>/api-catalog.md` + `api-inventory.json` and `notes/api-<stem>.md`.
4. **Notes Gate:** Confirm all expected `research/<topic>/notes/*.md` files are present.

If any gate fails, stop synthesis and report the exact incomplete sources before proceeding.

### 2. Read ALL Grounding Artifacts (Never Synthesize from Memory)

Read every one of these files in full:
- `research/<topic>/brief.md`
- `research/<topic>/sources-manifest.json`
- `research/<topic>/crawl-state.json`
- ALL `research/<topic>/notes/*.md` files
- ALL `research/<topic>/sources/api/*/api-catalog.md` and `api-inventory.json` files

Where notes reference ambiguous details, drill back into `research/<topic>/sources/{web,pdfs,api}/` to verify exact wording, numbers, or schemas.

### 3. Write `research/<topic>/SUMMARY.md` with Exact Required Sections

Write `research/<topic>/SUMMARY.md` using these exact 6 top-level sections:

1. **`## 1. Executive Overview`**
   - Concise synthesis answering the `brief.md` goal, key conclusions, architecture/system takeaways, and scope boundaries.
2. **`## 2. Source Registry & Coverage Audit`**
   - Complete table of all `S#` sources from `sources-manifest.json` (ID, type, title/URL/path, status).
   - Explicit crawl/ingestion audit from `crawl-state.json` and `meta.json`/`api-inventory.json`: `total_discovered`, `fetched`, `pending` (must be `0`), `failed` count + URLs/reasons, `skipped` count (duplicates, delegated PDFs), `needs_js_rendering` count + resolution status, blocked URLs, PDF pages inspected, and API endpoints cataloged.
3. **`## 3. Synthesized Findings by Theme`**
   - Cross-cutting thematic synthesis organized logically for the topic (combining web, PDF, and API findings rather than listing sources one by one).
4. **`## 4. Detailed Technical Reference`**
   - Concrete specs, architectures, configuration parameters, API surface summaries (auth, rate limits, pagination, key endpoints, webhooks), data models, limits, and exact figures.
5. **`## 5. Cross-Source Comparison & Contradictions`**
   - Explicit comparison table/notes identifying where sources agree, complement each other, or contradict (e.g., marketing page vs. API spec vs. PDF whitepaper, version mismatches, deprecated vs. current behavior). Never silently pick one side without noting the discrepancy.
6. **`## 6. Coverage Gaps & Suggested Discussion Questions for Phase 2`**
   - Unanswered questions, blocked/gated URLs, missing specs, or ambiguous requirements.
   - Actionable discussion questions to resolve with the user during Phase 2 (`interactive-doc-authoring`).

### 4. Enforce Inline Citations on Every Factual Claim

Every factual claim in `SUMMARY.md` must carry inline citations matching the source type:
- Web sources: `[S#]` (e.g., `[S2]`)
- PDF sources: `[S<id>#p<N>]` (e.g., `[S4#p12]`)
- API specs: `[API: METHOD /path]` plus `[S#]` (e.g., `[API: POST /v1/tokens] [S5]`)

---

## Quick Reference / Commands

| Task | Command / File |
| :--- | :--- |
| Check crawl gate | `python3 scripts/web_crawler.py status --state research/<topic>/crawl-state.json` |
| Source registry | `research/<topic>/sources-manifest.json` |
| Ingestion notes | `research/<topic>/notes/*.md` |
| API catalogs | `research/<topic>/sources/api/*/api-catalog.md` |
| Output master file | `research/<topic>/SUMMARY.md` |

---

## Completion Gate

Verify every check passes before claiming synthesis complete:
- [ ] `crawl-state.json` has `pending == 0` and all discovered PDFs/API specs are ingested.
- [ ] Every `notes/*.md`, `sources-manifest.json`, `crawl-state.json`, and `api-catalog.md` was read directly.
- [ ] `research/<topic>/SUMMARY.md` contains all 6 exact required sections.
- [ ] Section 2 includes accurate counts for fetched, failed, skipped, SPA (`needs_js_rendering`), and blocked sources.
- [ ] Every factual claim in `SUMMARY.md` has inline `[S#]`, `[S##pN]`, or `[API: METHOD /path]` citations.
- [ ] Cross-source contradictions and coverage gaps are explicitly documented.

---

## Common Mistakes / Red Flags

| Red Flag / Mistake | Why It Fails | Required Fix |
| :--- | :--- | :--- |
| Synthesizing before `pending == 0` | Produces incomplete findings from partial crawl | Verify all Phase 1 ingestion gates before starting |
| Listing summaries source-by-source | Fails to synthesize themes across sources | Organize Section 3 by theme and compare in Section 5 |
| Hiding contradictions between sources | Silently propagates stale docs or spec bugs | Surface every discrepancy in Section 5 with both citations |
| Uncited numbers or claims | Breaks Phase 2 traceability and auditability | Attach `[S#]`, `[S##pN]`, or `[API: METHOD /path]` to every claim |
