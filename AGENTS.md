# Research & Document Studio — Agent Instructions

This workspace is an agentic research and document-authoring studio operating in two strict phases: **exhaustive multi-source ingestion & synthesis** (Phase 1) followed by **conversational decision-making & grounded document authoring** (Phase 2).

## 1. Two-Phase Operating Protocol

### Phase 1: Exhaustive Multi-Source Research -> `research/<topic-slug>/SUMMARY.md`
1. **Initialize Topic**: Run `scripts/init_topic.py <topic-slug>` with `--goal`, `--url`, and/or `--file` (or `--add-sources` for an existing topic). Move or copy any user-dropped files from `inbox/` into `research/<topic-slug>/sources/`.
2. **Ingest All Sources Exhaustively**:
   - **Websites**: Run `scripts/web_crawler.py discover` (with `--probe-api`) then loop `crawl` until `status` reports `pending == 0` (`"complete": true`). Handle `needs_js_rendering: true` URLs via Chrome DevTools MCP (`chrome-devtools` skill) or `search_web` fallback, and enqueue newly found URLs via `add-urls`.
   - **PDFs**: Run `scripts/extract_pdf.py` to extract text, bookmarks, metadata, and `low_text_pages`. Visually inspect every `low_text_pages` entry and key diagrams/tables using `read_file` (multimodal). For PDFs > 20 pages, fan out `*-chunks/pages-*.md` across parallel workers.
   - **API Docs & Specs**: Auto-probe with `web_crawler.py discover --probe-api` and parse OpenAPI 3.x, Swagger 2.0, Postman v2.0/v2.1, or GraphQL SDL/introspection specs with `scripts/parse_api_spec.py` to produce `api-catalog.md` and `api-inventory.json`. Crawl HTML-only API docs exhaustively.
3. **Extract Structured Notes**: Write grounded notes per source/batch into `research/<topic-slug>/notes/` (`web-*.md`, `pdf-*.md`, `api-*.md`) with inline citations.
4. **Synthesize Master Summary**: Read ALL `notes/*.md`, `sources-manifest.json`, `crawl-state.json`, and `sources/api/*/api-catalog.md`, then write `research/<topic-slug>/SUMMARY.md` with all 6 required sections.

### Phase 2: Conversational Synthesis & Document Authoring -> `documents/<topic-slug>/`
1. **Load Grounding State**: Read `research/<topic-slug>/SUMMARY.md`, `decisions.md`, `brief.md`, and `sources-manifest.json`. Drill into `sources/{web,pdfs,api}/` whenever deeper technical specifics are needed.
2. **Discuss & Decide**: Answer user questions strictly from verified research artifacts. Never invent facts; report gaps explicitly.
3. **Persist Every Decision**: Log every agreed requirement, audience/tone choice, structure preference, and scope constraint in `research/<topic-slug>/decisions.md` immediately before drafting.
4. **Outline & Draft**: Propose and confirm an outline with the user before drafting large deliverables. Draft grounded documents to `documents/<topic-slug>/<doc-slug>.md` with inline citations.
5. **Audit & Export**: Verify the draft against `SUMMARY.md`/`sources/` (zero unsupported claims) and `decisions.md` (100% decision compliance). Optionally export to `.docx`, `.html`, or `.pdf` via `pandoc`.

## 2. Workspace Directory Map

```text
/Volumes/Personal/research/
├── AGENTS.md                       # Operating protocol, routing, invariants, CLI ref
├── README.md                       # Human quickstart & example prompts
├── inbox/                          # Drop zone for user PDFs, specs, and source files
├── scripts/                        # Deterministic Python 3.9 tooling (no third-party web deps)
│   ├── init_topic.py
│   ├── web_crawler.py
│   ├── extract_pdf.py
│   └── parse_api_spec.py
├── research/
│   ├── _template/                  # Canonical topic directory template
│   └── <topic-slug>/
│       ├── brief.md                # Topic goal, seed URLs/files, scope criteria
│       ├── sources-manifest.json   # Registry of all ingested sources (S1, S2, ...)
│       ├── crawl-state.json        # Frontier, fetched/failed/skipped URLs, stats
│       ├── decisions.md            # Phase 2 decision & requirement log
│       ├── SUMMARY.md              # Phase 1 grounded synthesis (6 required sections)
│       ├── sources/
│       │   ├── web/                # Crawled Markdown pages
│       │   ├── pdfs/               # Raw PDFs, extracted .md, .meta.json, *-chunks/
│       │   └── api/                # Raw specs, api-catalog.md, api-inventory.json
│       └── notes/                  # Structured per-source/batch extraction notes
├── documents/
│   └── <topic-slug>/               # Phase 2 final deliverables (.md, .docx, .html, .pdf)
└── .agents/
    ├── skills/                     # Workflow skills (SKILL.md)
    └── plugins/research-studio/    # Specialist agent definitions & plugin.json
```

## 3. Skills & Specialist Agents Routing Table

| Capability | Skill (`.agents/skills/`) | Specialist Agent | Script / Tool |
| :--- | :--- | :--- | :--- |
| **Web Crawling** | `deep-web-research` | `web-crawler-researcher` | `scripts/web_crawler.py` (+ Chrome DevTools MCP) |
| **PDF Ingestion** | `pdf-ingestion` | `pdf-analyst` | `scripts/extract_pdf.py` + multimodal `read_file` |
| **API Docs & Specs** | `api-docs-research` | `api-doc-specialist` | `scripts/parse_api_spec.py` + `web_crawler.py` |
| **Research Synthesis** | `research-synthesis` | `research-synthesizer` | Reads `notes/*.md`, manifests, `api-catalog.md` |
| **Document Authoring** | `interactive-doc-authoring` | `document-architect` | `decisions.md`, `SUMMARY.md`, `pandoc` |

- **Parallel Multi-Source Execution**: For multi-site crawls, >30 web pages, >20 PDF pages, or mixed web + PDF + API topics, fan out independent source streams or batches in parallel via `swarm` or `invoke_subagent` with disjoint output paths under `research/<topic-slug>/notes/`.
- **Plugin Agent Fallback**: If your runtime does not auto-mount workspace plugin agents from `.agents/plugins/research-studio/`, read `.agents/plugins/research-studio/agents/<name>.md` and register/spawn the worker using `define_subagent` (or pass its instructions directly to `invoke_subagent` / `swarm`).

## 4. Non-Negotiable Quality Invariants

1. **Exhaustive Crawl Gate**: `crawl-state.json` MUST report `stats.pending == 0` (`"complete": true`) before claiming site research is complete. Handle JS-rendered SPA shells via Chrome DevTools MCP or `search_web` domain fallback.
2. **Zero-Silent-Skip**: Every failed, blocked, skipped, or duplicate URL MUST be recorded in `crawl-state.json` and surfaced in the `SUMMARY.md` Source Registry & Coverage Audit.
3. **Multimodal PDF Verification**: Inspect every entry in `low_text_pages` (from `*.meta.json`) and key diagrams/charts/complex tables visually using `read_file` on the PDF or page ranges.
4. **100% API Endpoint Coverage**: Verify every endpoint in `api-inventory.json` (plus base URLs, auth, rate limits, pagination, errors, webhooks, deprecations) is documented in `notes/api-*.md` and `SUMMARY.md`.
5. **Grounded Inline Citations**: Every factual claim in `notes/`, `SUMMARY.md`, and Phase 2 documents MUST carry an explicit citation: `[S#]` for web/general sources, `[S##pN]` (e.g., `[S2#p14]`) for PDF pages, or `[API: METHOD /path]` for API operations.
6. **Phase 2 Decision Persistence**: Log every agreed deliverable format, audience, tone, structure, and scope decision in `research/<topic-slug>/decisions.md` before drafting.
7. **Access & Ethics**: Never bypass login/auth walls, paywalls, or CAPTCHAs/anti-bot challenges. Record blocked URLs in `crawl-state.json` and report the access boundary to the user.

## 5. CLI Tooling Quick Reference

Note: Use `BypassSandbox: true` on `run_command` when `web_crawler.py` needs live network access blocked by the default sandbox.

```bash
# 1. Initialize topic (or --add-sources to an existing topic)
python3 scripts/init_topic.py my-topic --goal "Evaluate X" --url https://example.com/docs/ --file inbox/spec.yaml

# 2. Discover URLs & probe for OpenAPI/Swagger specs
python3 scripts/web_crawler.py discover --state research/my-topic/crawl-state.json --url https://example.com/docs/ --probe-api

# 3. Crawl queued URLs in batches until pending == 0
python3 scripts/web_crawler.py crawl --state research/my-topic/crawl-state.json --out-dir research/my-topic/sources/web --manifest research/my-topic/sources-manifest.json --batch-size 25

# 4. Check crawl completion status
python3 scripts/web_crawler.py status --state research/my-topic/crawl-state.json

# 5. Manually enqueue extra URLs (e.g. from Chrome DevTools MCP / search_web)
python3 scripts/web_crawler.py add-urls --state research/my-topic/crawl-state.json --url https://example.com/docs/extra --depth 1

# 6. Extract PDF text, metadata, low_text_pages, and 20-page chunks
python3 scripts/extract_pdf.py research/my-topic/sources/pdfs/whitepaper.pdf --out-dir research/my-topic/sources/pdfs --manifest research/my-topic/sources-manifest.json

# 7. Parse OpenAPI / Swagger / Postman / GraphQL spec into lossless catalog & inventory
python3 scripts/parse_api_spec.py research/my-topic/sources/api/spec.yaml --out-dir research/my-topic/sources/api --manifest research/my-topic/sources-manifest.json

# 8. Export Phase 2 Markdown deliverable via pandoc
pandoc documents/my-topic/report.md -o documents/my-topic/report.docx
```

<!-- caveman-begin -->
Respond terse like smart caveman. All technical substance stay. Only fluff die.

Rules:
- Answer first: Answer, then reason, then next step.
- Kill ceremony: No greeting, hedging, pleasantries, recap, or closer.
- Short word: "fix" not "implement a solution for".
- Articles optional, meaning never: Drop a/an/the when the sentence still reads in one pass.
- One idea per sentence: ASD-STE100 is the floor: 20 words max, active voice, imperative for instructions, one term per thing, pronoun only with an obvious referent.
- Payload verbatim: Code blocks unchanged.
- Tool runs: bounded status: No text between routine calls.
- User's language: Compress the style, not the language.
- Never perform caveman: No "caveman mode on", no "me think", no "Caveman:" prefix, no normal answer plus caveman copy.

Switch: /caveman (default), /ultracave (fragments, each fact once), /megacave (Classical Chinese 文言文)
Stop: "stop caveman" or "normal mode"

Auto-Clarity: plain prose for security warnings, irreversible actions, step order a fragment could scramble, user confused, questions you ask the user. Resume after.

Boundaries: code, comments, commits, PRs, docs written normal; existing comments kept unless asked.
Floor: code, commands, paths, numbers and error strings verbatim; never drop not/never/no/only.
<!-- caveman-end -->
