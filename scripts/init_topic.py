#!/usr/bin/env python3
"""Initialize or update a research topic workspace under research/<topic-slug>/."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import posixpath
import re
import shutil
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


TRACKING_PARAM_PREFIXES = ("utm_",)
TRACKING_PARAM_EXACT = {"ref", "fbclid", "gclid"}
API_EXTENSIONS = {".json", ".yaml", ".yml", ".graphql", ".gql"}


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
    return slug


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(str(tmp_path), str(path))


def normalize_url(url: str) -> str:
    raw = url.strip()
    if not raw:
        return ""
    parts = urllib.parse.urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    hostname = (parts.hostname or "").lower()
    if not hostname:
        return ""
    port = parts.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    if ":" in hostname and not hostname.startswith("["):
        host_fmt = f"[{hostname}]"
    else:
        host_fmt = hostname
    netloc = f"{host_fmt}:{port}" if port is not None else host_fmt

    raw_path = parts.path or "/"
    had_trailing_slash = raw_path.endswith("/")
    norm_path = posixpath.normpath(raw_path)
    if not norm_path.startswith("/"):
        norm_path = "/" + norm_path
    if had_trailing_slash and not norm_path.endswith("/"):
        norm_path += "/"

    filtered_qs = []
    if parts.query:
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
            kl = k.lower()
            if kl in TRACKING_PARAM_EXACT or any(kl.startswith(p) for p in TRACKING_PARAM_PREFIXES):
                continue
            filtered_qs.append((k, v))
    query = urllib.parse.urlencode(filtered_qs, doseq=True)
    return urllib.parse.urlunsplit((scheme, netloc, norm_path, query, ""))


def derive_scope_prefix(normalized_url: str) -> Tuple[str, str]:
    parts = urllib.parse.urlsplit(normalized_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    path = parts.path or "/"
    if path == "/":
        prefix = f"{origin}/"
    elif path.endswith("/"):
        prefix = f"{origin}{path}"
    else:
        dir_path = posixpath.dirname(path)
        if not dir_path.endswith("/"):
            dir_path += "/"
        prefix = f"{origin}{dir_path}"
    return prefix, parts.netloc


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def next_source_id(sources: List[Dict[str, Any]]) -> str:
    max_num = 0
    for src in sources:
        sid = str(src.get("id", ""))
        m = re.match(r"^S(\d+)$", sid)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"S{max_num + 1}"


def render_brief_md(
    slug: str,
    goal: str,
    created_at: str,
    seeds: List[str],
    seed_files: List[str],
    scope_prefixes: List[str],
) -> str:
    goal_text = goal.strip() if goal.strip() else "_No goal specified yet._"
    urls_block = "\n".join(f"- `{u}`" for u in seeds) if seeds else "- _None provided_"
    files_block = "\n".join(f"- `{f}`" for f in seed_files) if seed_files else "- _None provided_"
    prefixes_block = "\n".join(f"- `{p}`" for p in scope_prefixes) if scope_prefixes else "- _None configured_"
    return (
        f"# Research Brief: {slug}\n\n"
        f"- **Topic Slug**: `{slug}`\n"
        f"- **Created (UTC)**: `{created_at}`\n"
        f"- **Goal**: {goal_text}\n\n"
        f"## Seed URLs\n\n{urls_block}\n\n"
        f"## Seed Files\n\n{files_block}\n\n"
        f"## Scope Prefixes\n\n{prefixes_block}\n\n"
        f"## Scope & Completion Criteria\n\n"
        f"- [ ] All seed URLs discovered and crawled recursively until `crawl-state.json` `pending == 0`\n"
        f"- [ ] All `needs_js_rendering` URLs inspected via headless browser or fallback search\n"
        f"- [ ] All `discovered_pdfs` and local PDFs extracted with `low_text_pages` visually verified\n"
        f"- [ ] All `discovered_api_specs` and local specs parsed with 100% endpoint coverage verified\n"
        f"- [ ] Structured source notes written under `notes/` with inline citations\n"
        f"- [ ] Grounded `SUMMARY.md` synthesized with Coverage Audit and Phase 2 discussion questions\n"
    )


def render_decisions_md(slug: str, created_at: str) -> str:
    return (
        f"# Phase 2 Decision & Requirement Log: {slug}\n\n"
        f"- **Topic Slug**: `{slug}`\n"
        f"- **Initialized (UTC)**: `{created_at}`\n\n"
        f"## Target Deliverable\n\n"
        f"- **Document Type**: _TBD (e.g., Technical Architecture Spec, Executive Brief, Integration Guide)_\n"
        f"- **Output Path**: `documents/{slug}/<doc-slug>.md`\n"
        f"- **Export Formats**: _TBD (Markdown / DOCX / HTML / PDF)_\n\n"
        f"## Audience & Tone\n\n"
        f"- **Primary Audience**: _TBD_\n"
        f"- **Tone & Depth**: _TBD_\n"
        f"- **Length / Constraints**: _TBD_\n\n"
        f"## Confirmed Decisions\n\n"
        f"| # | Decision | Rationale / Source | Timestamp (UTC) |\n"
        f"| --- | --- | --- | --- |\n\n"
        f"## Open Questions\n\n"
        f"- _Populate from `SUMMARY.md` Section 6 or user discussion._\n"
    )


def render_summary_stub_md(slug: str, created_at: str) -> str:
    return (
        f"# Research Summary: {slug}\n\n"
        f"> Status: **Initialized** (`{created_at}`) — Pending Phase 1 multi-source ingestion and synthesis.\n\n"
        f"Run Phase 1 ingestion (`web_crawler.py`, `extract_pdf.py`, `parse_api_spec.py`) and synthesize\n"
        f"all `notes/*.md` before replacing this stub with the complete grounded `SUMMARY.md`.\n"
    )


def recompute_crawl_stats(state: Dict[str, Any]) -> Dict[str, int]:
    fetched = state.get("fetched", {})
    needs_js = sum(
        1 for v in fetched.values() if isinstance(v, dict) and bool(v.get("needs_js_rendering"))
    )
    pending_count = len(state.get("pending", []))
    fetched_count = len(fetched)
    failed_count = len(state.get("failed", {}))
    skipped_count = len(state.get("skipped", {}))
    stats = {
        "total_discovered": pending_count + fetched_count + failed_count + skipped_count,
        "fetched": fetched_count,
        "pending": pending_count,
        "failed": failed_count,
        "skipped": skipped_count,
        "needs_js_rendering": needs_js,
    }
    state["stats"] = stats
    return stats


def flatten_arg_list(items: Optional[List[List[str]]]) -> List[str]:
    result: List[str] = []
    if not items:
        return result
    for group in items:
        for val in group:
            if val:
                result.append(val)
    return result


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Initialize or update a research topic workspace under research/<topic-slug>/."
    )
    parser.add_argument("topic", help="Topic name or slug (will be slugified to [a-z0-9-]+)")
    parser.add_argument("--goal", default="", help="Research goal statement")
    parser.add_argument(
        "--url",
        action="append",
        nargs="+",
        default=[],
        help="Seed URL(s) to enqueue for crawling",
    )
    parser.add_argument(
        "--file",
        action="append",
        nargs="+",
        default=[],
        help="Local seed file path(s) to copy and register in sources-manifest.json",
    )
    parser.add_argument(
        "--add-sources",
        action="store_true",
        help="Merge new URLs/files into an existing topic without overwriting SUMMARY.md or decisions.md",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing topic workspace if it already exists",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    slug = slugify(args.topic)
    if not slug:
        print("Error: topic slug is empty after slugification.", file=sys.stderr)
        return 1

    workspace_root = Path(__file__).resolve().parent.parent
    topic_dir = workspace_root / "research" / slug
    now = utc_now_iso()

    raw_urls = flatten_arg_list(args.url)
    raw_files = flatten_arg_list(args.file)

    normalized_urls: List[str] = []
    for raw_u in raw_urls:
        norm = normalize_url(raw_u)
        if not norm:
            print(f"Error: invalid HTTP(S) URL: {raw_u}", file=sys.stderr)
            return 1
        if norm not in normalized_urls:
            normalized_urls.append(norm)

    resolved_files: List[Path] = []
    for raw_f in raw_files:
        fp = Path(raw_f).expanduser().resolve()
        if not fp.is_file():
            print(f"Error: seed file does not exist: {raw_f}", file=sys.stderr)
            return 1
        resolved_files.append(fp)

    exists = topic_dir.exists()
    if exists and not args.add_sources and not args.force:
        print(
            f"Error: topic directory already exists: {topic_dir}. "
            f"Use --add-sources to merge or --force to overwrite.",
            file=sys.stderr,
        )
        return 1

    for sub in ("sources/web", "sources/pdfs", "sources/api", "notes"):
        (topic_dir / sub).mkdir(parents=True, exist_ok=True)

    manifest_path = topic_dir / "sources-manifest.json"
    state_path = topic_dir / "crawl-state.json"
    brief_path = topic_dir / "brief.md"
    decisions_path = topic_dir / "decisions.md"
    summary_path = topic_dir / "SUMMARY.md"

    is_merge = exists and args.add_sources and not args.force

    if is_merge and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["updated_at"] = now
    else:
        manifest = {
            "topic": slug,
            "created_at": now,
            "updated_at": now,
            "sources": [],
        }

    if is_merge and state_path.is_file():
        crawl_state = json.loads(state_path.read_text(encoding="utf-8"))
    else:
        crawl_state = {
            "topic": slug,
            "seeds": [],
            "scope_prefixes": [],
            "allowed_domains": [],
            "pending": [],
            "fetched": {},
            "failed": {},
            "skipped": {},
            "discovered_pdfs": [],
            "discovered_api_specs": [],
            "stats": {
                "total_discovered": 0,
                "fetched": 0,
                "pending": 0,
                "failed": 0,
                "skipped": 0,
                "needs_js_rendering": 0,
            },
        }

    existing_pending_urls = {
        entry.get("url") for entry in crawl_state.get("pending", []) if isinstance(entry, dict)
    }
    already_seen_urls = (
        existing_pending_urls
        | set(crawl_state.get("fetched", {}).keys())
        | set(crawl_state.get("failed", {}).keys())
        | set(crawl_state.get("skipped", {}).keys())
    )

    added_urls: List[str] = []
    for norm_u in normalized_urls:
        if norm_u not in crawl_state["seeds"]:
            crawl_state["seeds"].append(norm_u)
        prefix, netloc = derive_scope_prefix(norm_u)
        if prefix not in crawl_state["scope_prefixes"]:
            crawl_state["scope_prefixes"].append(prefix)
        if netloc not in crawl_state["allowed_domains"]:
            crawl_state["allowed_domains"].append(netloc)
        if norm_u not in already_seen_urls:
            crawl_state["pending"].append({"url": norm_u, "depth": 0, "source": "seed"})
            already_seen_urls.add(norm_u)
            added_urls.append(norm_u)

    recompute_crawl_stats(crawl_state)

    existing_hashes = {
        src.get("sha256"): src for src in manifest.get("sources", []) if isinstance(src, dict) and src.get("sha256")
    }
    copied_files: List[Dict[str, str]] = []
    for src_fp in resolved_files:
        ext = src_fp.suffix.lower()
        digest = file_sha256(src_fp)
        if is_merge and digest in existing_hashes:
            continue
        if ext == ".pdf":
            dest_dir = topic_dir / "sources" / "pdfs"
            src_type = "pdf"
        elif ext in API_EXTENSIONS:
            dest_dir = topic_dir / "sources" / "api"
            src_type = "api_spec"
        else:
            dest_dir = topic_dir / "sources"
            src_type = "file"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_fp = dest_dir / src_fp.name
        if dest_fp != src_fp:
            shutil.copy2(str(src_fp), str(dest_fp))
        sid = next_source_id(manifest["sources"])
        rel_local = str(dest_fp.relative_to(workspace_root))
        entry = {
            "id": sid,
            "type": src_type,
            "title": src_fp.stem,
            "filename": src_fp.name,
            "original_path": str(src_fp),
            "file": rel_local,
            "sha256": digest,
            "size_bytes": dest_fp.stat().st_size,
            "added_at": now,
        }
        manifest["sources"].append(entry)
        existing_hashes[digest] = entry
        copied_files.append({"id": sid, "type": src_type, "file": rel_local})

    manifest["updated_at"] = now

    write_json_atomic(manifest_path, manifest)
    write_json_atomic(state_path, crawl_state)

    if not is_merge:
        seed_file_paths = [
            str(s.get("file", "")) for s in manifest.get("sources", []) if isinstance(s, dict)
        ]
        brief_path.write_text(
            render_brief_md(
                slug=slug,
                goal=args.goal,
                created_at=now,
                seeds=crawl_state["seeds"],
                seed_files=seed_file_paths,
                scope_prefixes=crawl_state["scope_prefixes"],
            ),
            encoding="utf-8",
        )
        decisions_path.write_text(render_decisions_md(slug, now), encoding="utf-8")
        summary_path.write_text(render_summary_stub_md(slug, now), encoding="utf-8")
    else:
        if not brief_path.is_file():
            seed_file_paths = [
                str(s.get("file", "")) for s in manifest.get("sources", []) if isinstance(s, dict)
            ]
            brief_path.write_text(
                render_brief_md(
                    slug=slug,
                    goal=args.goal,
                    created_at=now,
                    seeds=crawl_state["seeds"],
                    seed_files=seed_file_paths,
                    scope_prefixes=crawl_state["scope_prefixes"],
                ),
                encoding="utf-8",
            )
        if not decisions_path.is_file():
            decisions_path.write_text(render_decisions_md(slug, now), encoding="utf-8")
        if not summary_path.is_file():
            summary_path.write_text(render_summary_stub_md(slug, now), encoding="utf-8")

    summary_out = {
        "topic": slug,
        "mode": "merged" if is_merge else "created",
        "topic_dir": str(topic_dir),
        "files": {
            "brief": str(brief_path),
            "sources_manifest": str(manifest_path),
            "crawl_state": str(state_path),
            "decisions": str(decisions_path),
            "summary": str(summary_path),
        },
        "added_urls": added_urls,
        "copied_files": copied_files,
        "stats": crawl_state["stats"],
    }
    print(json.dumps(summary_out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
