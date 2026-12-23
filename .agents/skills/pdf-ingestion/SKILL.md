---
name: pdf-ingestion
description: "Use when ingesting local or downloaded PDF documents—reports, whitepapers, manuals, or slide decks—into cited research notes, especially when pages contain scanned text, charts, or complex tables."
---

# PDF Ingestion

## Overview & Core Principle

Extract 100% of text and visual content from PDF documents with exact page-level traceability.

**Core Principle:** Text extraction alone misses scanned pages, charts, architecture diagrams, and multi-column tables. Always run `extract_pdf.py`, inspect `<stem>.meta.json` for `low_text_pages`, visually read those pages (plus complex visual pages) with Antigravity's multimodal `read_file` tool, and cite every claim with `[S<id>#p<N>]`.

**Owner Agent:** `pdf-analyst` (`.agents/plugins/research-studio/agents/pdf-analyst.md`).

---

## Step-by-Step Workflow

### 1. Stage and Register the PDF

Place or copy the PDF into `research/<topic>/sources/pdfs/`, or register it via `init_topic.py`:
```bash
python3 scripts/init_topic.py <topic-slug> --add-sources --file <path-to-pdf>
```

### 2. Run PDF Extraction

Execute `extract_pdf.py` against the PDF in `research/<topic>/sources/pdfs/`:
```bash
python3 scripts/extract_pdf.py research/<topic>/sources/pdfs/<file>.pdf \
  --out-dir research/<topic>/sources/pdfs \
  --manifest research/<topic>/sources-manifest.json
```
This generates:
- `<stem>.md`: Frontmatter, document metadata, TOC outline, and per-page text delimited by `## Page N` and `<!-- page:N -->`.
- `<stem>.meta.json`: Structured metadata, `outline`, `num_pages`, `total_chars`, `low_text_pages`, `chunks`, and `source_id`.
- `<stem>-chunks/pages-XXX-YYY.md`: Automatic 20-page chunk files when `num_pages > 20`.

### 3. Inspect `<stem>.meta.json` & Visually Read `low_text_pages`

1. Read `research/<topic>/sources/pdfs/<stem>.meta.json`.
2. Note `source_id` (e.g., `S3`), `num_pages`, `chunks`, and the `low_text_pages` array.
3. For **every** page listed in `low_text_pages` — and any page referencing figures, diagrams, charts, or broken table extraction — use `read_file` directly on the PDF file (or specific page ranges/chunks) to visually inspect the page via multimodal reading.
4. Transcribe key values, diagram relationships, and table contents with exact `[S<id>#p<N>]` page markers.

### 4. Read and Analyze 100% of Pages

- **Small/medium PDFs (`num_pages <= 20`):** Read `<stem>.md` completely and visually inspect all `low_text_pages` / visual pages with `read_file`.
- **Large PDFs (`num_pages > 20`):** Fan out `<stem>-chunks/pages-*.md` across parallel `pdf-analyst` subagents or swarm workers (one chunk or disjoint set of chunks per worker, never spawning recursive subagents). Pass each worker:
  - Its assigned `<stem>-chunks/pages-*.md` path(s)
  - The PDF path and any `low_text_pages` falling inside its chunk range for multimodal `read_file` verification
  - The exact `source_id` (`S#`)

### 5. Write Page-Cited Notes

Compile or merge findings into `research/<topic>/notes/pdf-<stem>.md` containing:
- Document metadata summary (`source_id`, title, author, `num_pages`, `low_text_pages` inspected)
- Section-by-section / theme-by-theme findings
- Transcribed tables, chart values, and diagram descriptions
- Coverage & extraction notes (confirming all `1..num_pages` were analyzed)

**Mandatory Citation Format:** Every factual claim must carry `[S<id>#p<N>]` (e.g., `[S3#p14]`). For multi-page spans, use `[S3#p14-15]`.

---

## Quick Reference / Commands

| Task | Command |
| :--- | :--- |
| Register PDF in topic | `python3 scripts/init_topic.py <topic> --add-sources --file <pdf_path>` |
| Extract text & chunks | `python3 scripts/extract_pdf.py research/<topic>/sources/pdfs/<file>.pdf --out-dir research/<topic>/sources/pdfs --manifest research/<topic>/sources-manifest.json` |
| Custom chunk/threshold | `python3 scripts/extract_pdf.py <pdf_path> --out-dir research/<topic>/sources/pdfs --manifest research/<topic>/sources-manifest.json --chunk-pages 20 --min-chars 50` |

---

## Completion Gate

Verify every check passes before reporting completion:
- [ ] PDF is registered in `research/<topic>/sources-manifest.json` with `source_id`.
- [ ] `<stem>.md` and `<stem>.meta.json` exist in `research/<topic>/sources/pdfs/`.
- [ ] 100% of pages (`1..num_pages`) were read (via `<stem>.md` or all `<stem>-chunks/pages-*.md`).
- [ ] Every page in `low_text_pages` (and any complex chart/diagram/table page) was visually inspected with `read_file`.
- [ ] `research/<topic>/notes/pdf-<stem>.md` exists and cites every factual claim with `[S<id>#p<N>]`.

---

## Common Mistakes / Red Flags

| Red Flag / Mistake | Why It Fails | Required Fix |
| :--- | :--- | :--- |
| Skipping `low_text_pages` visual check | Misses scanned pages, charts, and diagrams | Use `read_file` on the PDF for every `low_text_pages` entry |
| Reading only TOC or first/last pages | Violates 100% page coverage | Read every chunk in `<stem>-chunks/` via parallel `pdf-analyst` workers |
| Citing `[S3]` without `#pN` | Breaks page-level traceability during synthesis | Always cite `[S<id>#p<N>]` |
| Trusting garbled multi-column text | Columns/tables often interleave in raw text extraction | Verify complex tables visually with `read_file` |
