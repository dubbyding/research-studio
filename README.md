# Research & Document Studio

An agentic workspace for **exhaustive multi-source technical research** and **grounded document creation**.

## How the Two-Phase Workflow Works

### Phase 1 — Exhaustive Research (`research/<topic-slug>/`)
Agents ingest every source completely—never stopping at surface summaries:
- **Websites**: Recursive in-scope crawling (`scripts/web_crawler.py`) until `pending == 0`, with Chrome DevTools / search fallback for JS-rendered pages and explicit logging of any blocked/failed URLs.
- **PDFs**: Full-text extraction (`scripts/extract_pdf.py`) plus multimodal visual inspection of scanned/diagram pages (`low_text_pages`) and parallel chunk reading for large documents.
- **API Docs & Specs**: Automatic spec probing plus lossless cataloging (`scripts/parse_api_spec.py`) for OpenAPI 3.x, Swagger 2.0, Postman v2.0/v2.1, and GraphQL, verified against `api-inventory.json`.
- **Output**: Structured per-source notes in `notes/` and a fully cited master synthesis in `research/<topic-slug>/SUMMARY.md`.

### Phase 2 — Interactive Synthesis & Authoring (`documents/<topic-slug>/`)
Once Phase 1 is complete, you collaborate conversationally with the agent on top of `SUMMARY.md`:
- Ask follow-up questions grounded strictly in captured sources (`[S#]`, `[S##pN]`, `[API: METHOD /path]`).
- Align on target deliverable, audience, tone, structure, and scope—every decision is persisted in `research/<topic-slug>/decisions.md`.
- Confirm an outline, review grounded drafts in `documents/<topic-slug>/`, and optionally export to `.docx`, `.html`, or `.pdf` with `pandoc`.

## Workspace Layout

- `inbox/` — Drop local PDFs, OpenAPI/Swagger/Postman/GraphQL specs, or reference files here before starting a topic.
- `research/<topic-slug>/` — Topic workspace (`brief.md`, `sources-manifest.json`, `crawl-state.json`, `decisions.md`, `SUMMARY.md`, `sources/`, `notes/`).
- `research/_template/` — Canonical template structure for new topics.
- `documents/<topic-slug>/` — Final Phase 2 deliverables and exported documents.
- `scripts/` — Zero-dependency (+ `pypdf`) Python 3.9 CLI scripts used by agents.
- `.agents/` — Domain skills (`skills/`) and specialist agent definitions (`plugins/research-studio/`).

## Using `inbox/`

Place any local files you want researched into `inbox/` (for example, `inbox/architecture.pdf` or `inbox/openapi.yaml`), then mention them in your prompt. The agent will copy and register them into `research/<topic-slug>/sources/` via `scripts/init_topic.py --file ...`.

## Example Prompts

### 1. Single-Site Deep Research
> Research everything under `https://docs.example.com/v2/` for topic `example-v2`. Crawl every page until `pending == 0`, inspect any discovered PDFs or OpenAPI specs, and produce `research/example-v2/SUMMARY.md`.

### 2. Multi-Site + PDF + API Docs Research
> Start topic `payments-platform` using `https://docs.payments.example/guide/`, `https://developer.payments.example/reference/`, `inbox/compliance-guide.pdf`, and `inbox/payments-openapi.yaml`. Run web, PDF, and API ingestion in parallel, visually inspect any diagram/low-text PDF pages, verify 100% endpoint coverage, and synthesize `research/payments-platform/SUMMARY.md`.

### 3. Phase 2 Interactive Document Creation
> Read `research/payments-platform/SUMMARY.md` and `decisions.md`. Let's discuss an architecture decision record and integration guide for our backend team—ask clarifying questions, log our decisions in `decisions.md`, confirm an outline with me before drafting, and export the final document to `.docx`.
