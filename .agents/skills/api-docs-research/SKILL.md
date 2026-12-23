---
name: api-docs-research
description: "Use when researching REST, GraphQL, or Postman APIs—whether hosted developer portals or local OpenAPI, Swagger, Postman, or GraphQL spec files—where exhaustive endpoint and schema coverage is required."
---

# API Docs Research

## Overview & Core Principle

Produce a complete, lossless catalog and structured analysis of an API's entire surface—endpoints, schemas, auth, limits, webhooks, and deprecations.

**Core Principle:** Never summarize an API from a quickstart page or a handful of examples. Probe for machine-readable specs first, parse them losslessly with `parse_api_spec.py`, fall back to exhaustive crawling when only HTML docs exist, and verify 100% endpoint coverage against `api-inventory.json`.

**Owner Agent:** `api-doc-specialist` (`.agents/plugins/research-studio/agents/api-doc-specialist.md`).

---

## Step-by-Step Workflow

### 1. Locate Specs or Choose Ingestion Path

- **Hosted API doc site:** Run `web_crawler.py discover --probe-api` first to locate OpenAPI/Swagger JSON/YAML specs (`/openapi.json`, `/openapi.yaml`, `/swagger.json`, `/swagger.yaml`, `/v3/api-docs`, `/api-docs.json`):
  ```bash
  python3 scripts/web_crawler.py discover \
    --state research/<topic>/crawl-state.json \
    --url <api-docs-url> \
    --probe-api
  ```
  (Pass `BypassSandbox: true` on `run_command` if sandbox blocks network access.)
- **Local spec file (OpenAPI 3.x, Swagger 2.0, Postman v2.0/v2.1, GraphQL SDL/introspection):** Copy or register via `init_topic.py --add-sources --file <spec_path>` into `research/<topic>/sources/api/`.
- **HTML-only API portal (no spec found):** Execute the `deep-web-research` skill exhaustively across the API reference section until `crawl-state.json` reports `pending == 0`.

### 2. Parse Machine-Readable Specs

Run `parse_api_spec.py` on every local or downloaded spec file:
```bash
python3 scripts/parse_api_spec.py research/<topic>/sources/api/<spec-file> \
  --out-dir research/<topic>/sources/api \
  --manifest research/<topic>/sources-manifest.json
```
This writes into `research/<topic>/sources/api/<stem>/`:
- `api-catalog.md`: Complete lossless Markdown reference (overview, auth, servers, endpoint matrix, detailed endpoints by tag, webhooks, full schemas/types).
- `api-inventory.json`: Exact counts (`spec_type`, `title`, `version`, `total_endpoints`, `total_schemas`, `deprecated_endpoints`, `tags`, `auth_schemes`, and full `endpoints` list).

### 3. Cover the Complete API Surface Checklist

Analyze `api-catalog.md` + `api-inventory.json` (plus supplementary HTML guide pages for behavioral semantics like rate limits and pagination) to verify every item:
1. **Base URLs & Environments:** Production, sandbox, versioning prefixes, server variables.
2. **Authentication & Scopes:** Auth schemes (OAuth2 flows, API keys, Bearer/JWT, mTLS, HMAC), header formats, required scopes/permissions per endpoint.
3. **Rate Limits & Headers:** Quotas, burst/window headers (`X-RateLimit-*`, `Retry-After`), backoff guidance.
4. **Pagination & Idempotency:** Cursor/offset/page patterns, `Idempotency-Key` headers, concurrency/ETag headers.
5. **Every Endpoint:** HTTP method + path (or GraphQL Query/Mutation/Subscription), parameters (path/query/header/cookie), request body schemas, response schemas, and all HTTP/application error codes.
6. **Webhooks & Events:** Event names, payload schemas, signature verification, retry policies.
7. **Deprecations & Breaking Notes:** Deprecated endpoints/fields, sunset headers, migration replacements.

### 4. Verify 100% Endpoint Coverage & Write Notes

1. Compare every endpoint listed in `research/<topic>/sources/api/<stem>/api-inventory.json` (`total_endpoints` and `endpoints[]`) against your structured coverage. Every endpoint must be accounted for.
2. Write structured notes to `research/<topic>/notes/api-<stem>.md`:
   - Summarize architecture, auth, cross-cutting conventions (rate limits, pagination, idempotency, errors), webhooks, deprecations, and endpoint/schema highlights.
   - Reference `sources/api/<stem>/api-catalog.md` for full lossless payload schemas.
   - Cite every claim with `[API: METHOD /path]` (or `[API: Query.name]` / `[API: Mutation.name]` for GraphQL) alongside `[S#]`.

---

## Quick Reference / Commands

| Task | Command |
| :--- | :--- |
| Probe hosted API docs | `python3 scripts/web_crawler.py discover --state research/<topic>/crawl-state.json --url <url> --probe-api` |
| Register local spec | `python3 scripts/init_topic.py <topic> --add-sources --file <spec_path>` |
| Parse API spec | `python3 scripts/parse_api_spec.py research/<topic>/sources/api/<spec> --out-dir research/<topic>/sources/api --manifest research/<topic>/sources-manifest.json` |

---

## Completion Gate

Verify every check passes before reporting completion:
- [ ] Hosted portals were probed via `web_crawler.py discover --probe-api` (or crawled via `deep-web-research` if HTML-only).
- [ ] All discovered/provided spec files were parsed via `parse_api_spec.py`, producing `api-catalog.md` and `api-inventory.json`.
- [ ] 100% of `endpoints` in `api-inventory.json` are covered (zero omitted endpoints or schemas).
- [ ] Full API Surface Checklist (base URLs, auth/scopes, rate limits, pagination/idempotency, endpoints, errors, webhooks, deprecations) is addressed.
- [ ] `research/<topic>/notes/api-<stem>.md` is written using `[API: METHOD /path]` and `[S#]` citations.

---

## Common Mistakes / Red Flags

| Red Flag / Mistake | Why It Fails | Required Fix |
| :--- | :--- | :--- |
| Parsing only a few endpoints manually | Misses hidden parameters, errors, and schemas | Always run `parse_api_spec.py` for lossless extraction |
| Skipping HTML guides when a spec exists | Specs often omit rate-limit rules, pagination prose, and auth flows | Crawl supplementary conceptual/auth/rate-limit pages alongside the spec |
| Omitting deprecated endpoints | Breaks migration/compatibility analysis | Record all deprecated operations and sunset notes explicitly |
| Missing `[API: METHOD /path]` citations | Prevents exact endpoint traceability in `SUMMARY.md` | Attach `[API: METHOD /path]` and `[S#]` to every API claim |
