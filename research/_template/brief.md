# Topic Research Brief

- **Topic:** `<topic-slug>`
- **Goal:** <Describe the research objective and intended Phase 2 deliverables>
- **Created:** <ISO-8601 UTC timestamp>

## Seed URLs

- <None specified>

## Seed Files

- <None specified>

## Scope & Completion Criteria

- [ ] All seed URLs crawled recursively until `crawl-state.json` reports `stats.pending == 0` (`"complete": true`).
- [ ] All `needs_js_rendering` URLs inspected via Chrome DevTools MCP or `search_web` fallback, with discovered links enqueued.
- [ ] All discovered and seed PDFs extracted via `scripts/extract_pdf.py` and every `low_text_pages` / diagram page visually verified via `read_file`.
- [ ] All API specs parsed via `scripts/parse_api_spec.py` with 100% endpoint coverage verified against `api-inventory.json`.
- [ ] Structured, cited notes written under `notes/` (`[S#]`, `[S##pN]`, `[API: METHOD /path]`).
- [ ] Grounded `SUMMARY.md` synthesized with all 6 required sections and zero silent skips.
