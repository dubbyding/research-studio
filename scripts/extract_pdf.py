#!/usr/bin/env python3
"""Extract text, metadata, outline, and page chunks from a PDF via pypdf."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from pypdf import PdfReader


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(str(tmp_path), str(path))


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def safe_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def extract_outline_items(
    reader: PdfReader, items: Any, level: int = 1
) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    if not items:
        return result
    for item in items:
        if isinstance(item, list):
            result.extend(extract_outline_items(reader, item, level=level + 1))
            continue
        title = None
        if hasattr(item, "title"):
            title = safe_str(getattr(item, "title"))
        if not title and isinstance(item, dict):
            title = safe_str(item.get("/Title"))
        if not title:
            title = safe_str(item) or "(untitled)"
        page_num: Optional[int] = None
        try:
            page_idx = reader.get_destination_page_number(item)
            if isinstance(page_idx, int) and page_idx >= 0:
                page_num = page_idx + 1
        except Exception:
            page_num = None
        result.append({"title": title, "page": page_num, "level": level})
    return result


def register_in_manifest(
    manifest_path: Path,
    pdf_path: Path,
    digest: str,
    title: Optional[str],
    num_pages: int,
    low_text_pages: List[int],
    md_path: Path,
    meta_path: Path,
    chunks: List[Dict[str, Any]],
) -> str:
    now = utc_now_iso()
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {
            "topic": manifest_path.parent.name,
            "created_at": now,
            "updated_at": now,
            "sources": [],
        }

    sources: List[Dict[str, Any]] = manifest.setdefault("sources", [])
    resolved_pdf = str(pdf_path.resolve())
    existing_idx: Optional[int] = None
    max_num = 0
    for idx, src in enumerate(sources):
        if not isinstance(src, dict):
            continue
        sid = str(src.get("id", ""))
        m = re.match(r"^S(\d+)$", sid)
        if m:
            max_num = max(max_num, int(m.group(1)))
        if (
            src.get("sha256") == digest
            or src.get("original_path") == resolved_pdf
            or src.get("filename") == pdf_path.name
        ):
            existing_idx = idx

    if existing_idx is not None:
        source_id = str(sources[existing_idx].get("id") or f"S{max_num + 1}")
        entry = dict(sources[existing_idx])
    else:
        source_id = f"S{max_num + 1}"
        entry = {"id": source_id, "added_at": now}

    entry.update(
        {
            "id": source_id,
            "type": "pdf",
            "title": title or pdf_path.stem,
            "filename": pdf_path.name,
            "original_path": resolved_pdf,
            "file": str(pdf_path),
            "markdown_path": str(md_path),
            "meta_path": str(meta_path),
            "sha256": digest,
            "num_pages": num_pages,
            "low_text_pages": low_text_pages,
            "chunks": chunks,
            "updated_at": now,
        }
    )

    if existing_idx is not None:
        sources[existing_idx] = entry
    else:
        sources.append(entry)

    manifest["updated_at"] = now
    write_json_atomic(manifest_path, manifest)
    return source_id


def peek_manifest_source_id(manifest_path: Optional[Path], pdf_path: Path, digest: str) -> str:
    if not manifest_path or not manifest_path.is_file():
        return "S_PDF"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return "S_PDF"
    sources = manifest.get("sources", [])
    resolved_pdf = str(pdf_path.resolve())
    max_num = 0
    for src in sources:
        if not isinstance(src, dict):
            continue
        sid = str(src.get("id", ""))
        m = re.match(r"^S(\d+)$", sid)
        if m:
            max_num = max(max_num, int(m.group(1)))
        if (
            src.get("sha256") == digest
            or src.get("original_path") == resolved_pdf
            or src.get("filename") == pdf_path.name
        ):
            return sid or f"S{max_num + 1}"
    return f"S{max_num + 1}"


def format_page_block(page_num: int, text: str, is_low_text: bool) -> str:
    lines = [f"## Page {page_num}", f"<!-- page:{page_num} -->", ""]
    if is_low_text:
        lines.append("> [LOW TEXT PAGE - inspect visually with read_file]")
        lines.append("")
    cleaned = text.strip()
    if cleaned:
        lines.append(cleaned)
    elif not is_low_text:
        lines.append("_No text extracted._")
    lines.append("")
    return "\n".join(lines)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract PDF text, metadata, outline, and page chunks."
    )
    parser.add_argument("pdf_path", help="Path to the PDF file")
    parser.add_argument("--out-dir", required=True, help="Output directory for extracted markdown and metadata")
    parser.add_argument("--manifest", default=None, help="Optional path to sources-manifest.json")
    parser.add_argument("--chunk-pages", type=int, default=20, help="Pages per chunk when num_pages > chunk_pages")
    parser.add_argument("--min-chars", type=int, default=50, help="Minimum stripped chars before flagging low-text page")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    pdf_path = Path(args.pdf_path).expanduser()
    if not pdf_path.is_file():
        print(f"Error: PDF file not found: {pdf_path}", file=sys.stderr)
        return 1

    out_dir = Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(args.manifest).expanduser() if args.manifest else None

    try:
        reader = PdfReader(str(pdf_path))
        if reader.is_encrypted:
            decrypt_res = reader.decrypt("")
            if not decrypt_res:
                print(f"Error: PDF is encrypted and requires a password: {pdf_path}", file=sys.stderr)
                return 1
    except Exception as exc:
        print(f"Error opening PDF {pdf_path}: {exc}", file=sys.stderr)
        return 1

    raw_meta = reader.metadata
    title = safe_str(getattr(raw_meta, "title", None)) if raw_meta else None
    author = safe_str(getattr(raw_meta, "author", None)) if raw_meta else None
    subject = safe_str(getattr(raw_meta, "subject", None)) if raw_meta else None
    creator = safe_str(getattr(raw_meta, "creator", None)) if raw_meta else None
    producer = safe_str(getattr(raw_meta, "producer", None)) if raw_meta else None
    num_pages = len(reader.pages)

    outline: List[Dict[str, Any]] = []
    try:
        outline = extract_outline_items(reader, reader.outline)
    except Exception:
        outline = []

    digest = file_sha256(pdf_path)
    source_id = peek_manifest_source_id(manifest_path, pdf_path, digest)
    now = utc_now_iso()

    page_blocks: List[str] = []
    page_char_counts: Dict[str, int] = {}
    low_text_pages: List[int] = []
    total_chars = 0

    for idx in range(num_pages):
        page_num = idx + 1
        try:
            text = reader.pages[idx].extract_text() or ""
        except Exception:
            text = ""
        stripped_len = len(text.strip())
        page_char_counts[str(page_num)] = stripped_len
        total_chars += stripped_len
        is_low = stripped_len < args.min_chars
        if is_low:
            low_text_pages.append(page_num)
        page_blocks.append(format_page_block(page_num, text, is_low))

    stem = pdf_path.stem
    md_path = out_dir / f"{stem}.md"
    meta_path = out_dir / f"{stem}.meta.json"

    frontmatter = [
        "---",
        f"source_id: {source_id}",
        f"source_file: {json.dumps(str(pdf_path))}",
        f"title: {json.dumps(title or stem)}",
        f"author: {json.dumps(author or '')}",
        f"num_pages: {num_pages}",
        f"total_chars: {total_chars}",
        f"low_text_pages: {json.dumps(low_text_pages)}",
        f"extracted_at: {now}",
        "---",
        "",
        f"# {title or stem}",
        "",
        "## Document Metadata",
        "",
        f"- **Source ID**: `{source_id}`",
        f"- **PDF Path**: `{pdf_path}`",
        f"- **Pages**: {num_pages}",
        f"- **Total Extracted Chars**: {total_chars}",
        f"- **Author**: {author or '_N/A_'}",
        f"- **Subject**: {subject or '_N/A_'}",
        f"- **Creator**: {creator or '_N/A_'}",
        f"- **Producer**: {producer or '_N/A_'}",
        f"- **Low-Text Pages (< {args.min_chars} chars)**: {low_text_pages if low_text_pages else 'None'}",
        "",
    ]

    if outline:
        frontmatter.append("## Table of Contents / Outline")
        frontmatter.append("")
        for entry in outline:
            indent = "  " * max(0, int(entry.get("level", 1)) - 1)
            page_ref = f" (p. {entry['page']})" if entry.get("page") is not None else ""
            frontmatter.append(f"{indent}- {entry['title']}{page_ref}")
        frontmatter.append("")

    full_md = "\n".join(frontmatter) + "\n" + "\n".join(page_blocks)
    md_path.write_text(full_md, encoding="utf-8")

    chunks: List[Dict[str, Any]] = []
    chunk_size = max(1, int(args.chunk_pages))
    if num_pages > chunk_size:
        chunks_dir = out_dir / f"{stem}-chunks"
        chunks_dir.mkdir(parents=True, exist_ok=True)
        pad_width = max(3, len(str(num_pages)))
        for start_idx in range(0, num_pages, chunk_size):
            end_idx = min(num_pages, start_idx + chunk_size)
            start_page = start_idx + 1
            end_page = end_idx
            chunk_name = f"pages-{start_page:0{pad_width}d}-{end_page:0{pad_width}d}.md"
            chunk_path = chunks_dir / chunk_name
            chunk_low = [p for p in low_text_pages if start_page <= p <= end_page]
            chunk_header = [
                "---",
                f"source_id: {source_id}",
                f"source_file: {json.dumps(str(pdf_path))}",
                f"page_range: {start_page}-{end_page}",
                f"low_text_pages: {json.dumps(chunk_low)}",
                "---",
                "",
                f"# {title or stem} — Pages {start_page}–{end_page}",
                "",
            ]
            chunk_body = "\n".join(page_blocks[start_idx:end_idx])
            chunk_path.write_text("\n".join(chunk_header) + "\n" + chunk_body, encoding="utf-8")
            chunks.append(
                {
                    "start_page": start_page,
                    "end_page": end_page,
                    "path": str(chunk_path),
                    "low_text_pages": chunk_low,
                }
            )

    if manifest_path is not None:
        source_id = register_in_manifest(
            manifest_path=manifest_path,
            pdf_path=pdf_path,
            digest=digest,
            title=title,
            num_pages=num_pages,
            low_text_pages=low_text_pages,
            md_path=md_path,
            meta_path=meta_path,
            chunks=chunks,
        )

    meta_obj = {
        "source_id": source_id,
        "pdf_path": str(pdf_path),
        "title": title,
        "author": author,
        "subject": subject,
        "creator": creator,
        "producer": producer,
        "num_pages": num_pages,
        "total_chars": total_chars,
        "min_chars": args.min_chars,
        "low_text_pages": low_text_pages,
        "page_char_counts": page_char_counts,
        "outline": outline,
        "chunks": chunks,
        "markdown_path": str(md_path),
        "extracted_at": now,
    }
    write_json_atomic(meta_path, meta_obj)

    summary_out = {
        "source_id": source_id,
        "pdf_path": str(pdf_path),
        "title": title or stem,
        "num_pages": num_pages,
        "total_chars": total_chars,
        "low_text_pages": low_text_pages,
        "markdown_path": str(md_path),
        "meta_path": str(meta_path),
        "chunk_count": len(chunks),
        "chunks": [c["path"] for c in chunks],
    }
    print(json.dumps(summary_out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
