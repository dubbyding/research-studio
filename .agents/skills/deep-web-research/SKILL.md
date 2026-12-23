---
name: deep-web-research
description: "Use when researching websites, online documentation, blogs, or web knowledge bases where complete site coverage and cited source notes are required."
---

# Deep Web Research

## Overview & Core Principle

Exhaustively crawl target websites, documentation portals, and online knowledge bases without silent omissions, then extract cited source notes.

**Core Principle:** A website is never "researched" after reading two pages. Run recursive discovery and batched crawling until `crawl-state.json` reports `"complete": true` (`pending == 0`), inspect SPA shells via headless browser or search fallback, delegate discovered PDFs and API specs to their specialist skills, and cite every claim with `[S#]`.

**Owner Agent:** `web-crawler-researcher` (`.agents/plugins/research-studio/agents/web-crawler-researcher.md`).

---

## Step-by-Step Workflow

### 1. Initialize or Extend the Topic

- New topic:
  ```bash
  python3 scripts/init_topic.py <topic-slug> --goal "<research goal>" --url <seed-url> ...
  ```
- Existing topic adding new web seeds:
  ```bash
  python3 scripts/init_topic.py <topic-slug> --add-sources --url <seed-url> ...
  ```

### 2. Discover Site Structure (`robots.txt`, `llms.txt`, Sitemaps, API Specs)

Run `discover` with `--probe-api`:
```bash
python3 scripts/web_crawler.py discover \
  --state research/<topic>/crawl-state.json \
  --url <seed-url> \
  --probe-api
```
- **Sandbox Network Note:** If `run_command` fails due to sandbox network isolation, re-run the exact command with `BypassSandbox: true`.
- **Scope Options:** Pass `--scope-prefix <prefix>` to constrain crawling to specific subpaths, or `--same-domain` when links across the entire origin are needed.

### 3. Crawl Exhaustively in Batches Until `pending == 0`

Loop `crawl` until `status` reports `"complete": true`:
```bash
python3 scripts/web_crawler.py crawl \
  --state research/<topic>/crawl-state.json \
  --out-dir research/<topic>/sources/web \
  --manifest research/<topic>/sources-manifest.json \
  --batch-size 25
```
Check progress after batches:
```bash
python3 scripts/web_crawler.py status --state research/<topic>/crawl-state.json
```
Do not stop while `pending > 0`.

### 4. Handle JavaScript SPA Shells (`needs_js_rendering: true`)

Inspect `status` output for any URLs flagged `needs_js_rendering: true`:
1. **Primary (Chrome DevTools MCP):** Use the `chrome-devtools` skill (`new_page`, `wait_for`, `take_snapshot`, `evaluate_script`) to render the page, extract its full text/Markdown, and collect any newly revealed in-scope links.
2. **Fallback:** If Chrome DevTools MCP is unavailable, use `search_web` scoped to `domain` plus targeted queries to recover missing page content.
3. Save rendered content into `research/<topic>/sources/web/` (updating `sources-manifest.json` if new), and enqueue newly discovered links via:
   ```bash
   python3 scripts/web_crawler.py add-urls --state research/<topic>/crawl-state.json --url <new-url> ...
   ```
   Then run `crawl` again until `pending == 0`.

### 5. Delegate Non-Web Artifacts Discovered During Crawl

Inspect `discovered_pdfs` and `discovered_api_specs` in `crawl-state.json` / `status`:
- **PDFs (`discovered_pdfs`):** Hand off to the `pdf-ingestion` skill (`pdf-analyst`). Download or place PDFs in `research/<topic>/sources/pdfs/` and run `extract_pdf.py`.
- **API Specs (`discovered_api_specs`):** Hand off to the `api-docs-research` skill (`api-doc-specialist`). Save specs in `research/<topic>/sources/api/` and run `parse_api_spec.py`.

### 6. Extract Structured Notes with `[S#]` Citations

- **Small crawls (<= 30 pages, single site):** Read all files in `research/<topic>/sources/web/` and write `research/<topic>/notes/web-<domain-or-topic>.md`.
- **Large or multi-site crawls (> 30 pages):** Fan out disjoint batches or domains across parallel subagents or swarm workers (`web-crawler-researcher` in isolated worker mode — never spawn recursive subagents from a worker). Each worker reads its assigned `sources/web/*.md` files and writes `research/<topic>/notes/web-<domain-or-batch>.md`.
- Cite every factual claim with the exact manifest source ID `[S#]` (e.g., `[S4]`).

### 7. Respect Access Controls & Log Gaps

- **NEVER** bypass authentication walls, paywalls, or CAPTCHAs.
- Record all blocked (`401`/`403`/`429`), failed, or unrenderable URLs in `crawl-state.json` and document them in the **Coverage & Gaps** section of `notes/web-*.md`.

---

## Quick Reference / Commands

| Task | Command |
| :--- | :--- |
| Init topic | `python3 scripts/init_topic.py <topic> --goal "..." --url <url>` |
| Add seeds | `python3 scripts/init_topic.py <topic> --add-sources --url <url>` |
| Discover | `python3 scripts/web_crawler.py discover --state research/<topic>/crawl-state.json --url <url> --probe-api` |
| Crawl batch | `python3 scripts/web_crawler.py crawl --state research/<topic>/crawl-state.json --out-dir research/<topic>/sources/web --manifest research/<topic>/sources-manifest.json --batch-size 25` |
| Check status | `python3 scripts/web_crawler.py status --state research/<topic>/crawl-state.json` |
| Add URLs | `python3 scripts/web_crawler.py add-urls --state research/<topic>/crawl-state.json --url <url> --depth 0` |

---

## Completion Gate

Verify every check passes before reporting completion:
- [ ] `python3 scripts/web_crawler.py status --state research/<topic>/crawl-state.json` returns `"complete": true` (`pending == 0`).
- [ ] Every `needs_js_rendering: true` URL was rendered via `chrome-devtools` MCP or resolved via `search_web` fallback (or logged as blocked).
- [ ] Every URL in `discovered_pdfs` is delegated/tracked for `pdf-ingestion`.
- [ ] Every spec in `discovered_api_specs` is delegated/tracked for `api-docs-research`.
- [ ] All `research/<topic>/sources/web/*.md` files are analyzed into `research/<topic>/notes/web-*.md` with `[S#]` citations.
- [ ] All failed, skipped, or access-blocked URLs are explicitly recorded in Coverage & Gaps.

---

## Common Mistakes / Red Flags

| Red Flag / Mistake | Why It Fails | Required Fix |
| :--- | :--- | :--- |
| Stopping after `crawl` batch 1 | Leaves `pending > 0` and misses linked docs | Loop `crawl` until `status` reports `"complete": true` |
| Ignoring `needs_js_rendering` | Saves empty React/Next.js shells as "read" | Render via `chrome-devtools` MCP or `search_web` fallback |
| Skipping `discover --probe-api` | Misses `sitemap.xml`, `llms.txt`, and `/openapi.json` | Always run `discover --probe-api` before `crawl` |
| Summarizing >30 pages in one context | Drops details and exceeds context limits | Fan out disjoint batches to parallel `web-crawler-researcher` workers |
| Attempting to bypass login/CAPTCHA | Violates security & sandbox rules | Stop on auth/CAPTCHA gates and log URL under Coverage & Gaps |
