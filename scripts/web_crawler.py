#!/usr/bin/env python3
"""Stdlib-only recursive web discovery and crawling CLI for Research & Document Studio."""

from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import io
import json
import os
import posixpath
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


TRACKING_PARAM_PREFIXES = ("utm_",)
TRACKING_PARAM_EXACT = {"ref", "fbclid", "gclid"}

ASSET_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".css",
    ".js",
    ".mjs",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".mp3",
    ".webm",
    ".avi",
    ".zip",
    ".tar",
    ".gz",
    ".dmg",
    ".exe",
}

API_PROBE_PATHS = (
    "/openapi.json",
    "/openapi.yaml",
    "/swagger.json",
    "/swagger.yaml",
    "/v3/api-docs",
    "/api-docs.json",
)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (compatible; ResearchStudioCrawler/1.0; +https://localhost)"
)

MAX_CHILD_SITEMAPS = 20


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(str(tmp_path), str(path))


def load_or_init_state(state_path: Path) -> Dict[str, Any]:
    if state_path.is_file():
        return json.loads(state_path.read_text(encoding="utf-8"))
    return {
        "topic": state_path.parent.name,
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


def recompute_stats(state: Dict[str, Any]) -> Dict[str, int]:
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


def normalize_url(url: str, base: Optional[str] = None) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if raw.startswith("#"):
        return ""
    lower_raw = raw.lower()
    if lower_raw.startswith(("mailto:", "javascript:", "tel:", "data:", "blob:")):
        return ""
    if base:
        raw = urllib.parse.urljoin(base, raw)
    parts = urllib.parse.urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    hostname = (parts.hostname or "").lower()
    if not hostname:
        return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    host_fmt = f"[{hostname}]" if (":" in hostname and not hostname.startswith("[")) else hostname
    netloc = f"{host_fmt}:{port}" if port is not None else host_fmt

    raw_path = parts.path or "/"
    had_trailing_slash = raw_path.endswith("/")
    norm_path = posixpath.normpath(raw_path)
    if not norm_path.startswith("/"):
        norm_path = "/" + norm_path
    if had_trailing_slash and not norm_path.endswith("/"):
        norm_path += "/"

    filtered_qs: List[Tuple[str, str]] = []
    if parts.query:
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
            kl = k.lower()
            if kl in TRACKING_PARAM_EXACT or any(kl.startswith(p) for p in TRACKING_PARAM_PREFIXES):
                continue
            filtered_qs.append((k, v))
    query = urllib.parse.urlencode(filtered_qs, doseq=True)
    return urllib.parse.urlunsplit((scheme, netloc, norm_path, query, ""))


def is_asset_url(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    ext = posixpath.splitext(parts.path.lower())[1]
    return ext in ASSET_EXTENSIONS


def is_pdf_url(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    return parts.path.lower().endswith(".pdf")


def is_in_scope(
    url: str,
    scope_prefixes: List[str],
    allowed_domains: List[str],
    same_domain: bool = False,
) -> bool:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return False
    netloc = parts.netloc.lower()
    allowed_lower = {d.lower() for d in allowed_domains if d}
    if same_domain or not scope_prefixes:
        return netloc in allowed_lower
    for prefix in scope_prefixes:
        if not prefix:
            continue
        if url.startswith(prefix):
            return True
        if prefix.endswith("/") and url == prefix[:-1]:
            return True
    return False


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


def url_to_slug(url: str, title: str = "") -> str:
    if title.strip():
        candidate = title.strip()
    else:
        parts = urllib.parse.urlsplit(url)
        path = parts.path.strip("/") or parts.netloc
        candidate = path.replace("/", "-")
    slug = re.sub(r"[^a-z0-9]+", "-", candidate.lower()).strip("-")
    if not slug:
        slug = "page"
    return slug[:80].strip("-") or "page"


def seen_url_set(state: Dict[str, Any]) -> Set[str]:
    seen: Set[str] = set()
    for entry in state.get("pending", []):
        if isinstance(entry, dict) and entry.get("url"):
            seen.add(entry["url"])
    seen.update(state.get("fetched", {}).keys())
    seen.update(state.get("failed", {}).keys())
    seen.update(state.get("skipped", {}).keys())
    return seen


def add_discovered_pdf(state: Dict[str, Any], url: str, discovered_from: str) -> None:
    pdfs = state.setdefault("discovered_pdfs", [])
    for item in pdfs:
        if isinstance(item, dict) and item.get("url") == url:
            return
        if item == url:
            return
    pdfs.append({"url": url, "discovered_from": discovered_from})


def add_discovered_api_spec(
    state: Dict[str, Any],
    url: str,
    discovered_from: str,
    content_type: str = "",
    saved_path: Optional[str] = None,
) -> None:
    specs = state.setdefault("discovered_api_specs", [])
    for item in specs:
        if isinstance(item, dict) and item.get("url") == url:
            if saved_path and not item.get("saved_path"):
                item["saved_path"] = saved_path
            return
        if item == url:
            return
    entry: Dict[str, Any] = {
        "url": url,
        "discovered_from": discovered_from,
        "content_type": content_type,
    }
    if saved_path:
        entry["saved_path"] = saved_path
    specs.append(entry)


class HtmlToMarkdownParser(HTMLParser):
    """Converts HTML to clean Markdown while collecting every <a href> across the document."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header"}
    BLOCK_BREAK_TAGS = {"p", "div", "section", "article", "main", "hr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: List[str] = []
        self.title: str = ""

        self._in_title: bool = False
        self._title_parts: List[str] = []

        self._skip_stack: List[str] = []
        self._main_depth: int = 0
        self._body_depth: int = 0

        self._main_chunks: List[str] = []
        self._body_chunks: List[str] = []

        self._pre_depth: int = 0
        self._code_depth: int = 0
        self._pre_lang: str = ""
        self._pre_buffer: List[str] = []
        self._code_buffer: List[str] = []

        self._list_stack: List[Tuple[str, int]] = []
        self._blockquote_depth: int = 0

        self._in_link: bool = False
        self._link_href: str = ""
        self._link_text: List[str] = []

        self._in_table: bool = False
        self._table_rows: List[List[str]] = []
        self._current_row: List[str] = []
        self._in_cell: bool = False
        self._cell_is_header: bool = False
        self._row_has_header: List[bool] = []
        self._cell_buffer: List[str] = []

    def _emit(self, text: str) -> None:
        if not text:
            return
        if self._in_cell:
            self._cell_buffer.append(text)
            return
        if self._in_link and self._pre_depth == 0:
            self._link_text.append(text)
            return
        if self._main_depth > 0:
            self._main_chunks.append(text)
        self._body_chunks.append(text)

    @staticmethod
    def _attr_map(attrs: List[Tuple[str, Optional[str]]]) -> Dict[str, str]:
        return {k.lower(): (v or "") for k, v in attrs}

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_dict = self._attr_map(attrs)

        if t == "a":
            href = attr_dict.get("href", "").strip()
            if href:
                self.links.append(href)

        if t == "title":
            self._in_title = True

        if t in self.SKIP_TAGS:
            self._skip_stack.append(t)
            return

        if self._skip_stack:
            return

        if t in ("main", "article"):
            self._main_depth += 1
        elif t == "body":
            self._body_depth += 1

        if t == "pre":
            self._pre_depth += 1
            if self._pre_depth == 1:
                cls = attr_dict.get("class", "")
                m = re.search(r"(?:language-|lang-)([a-zA-Z0-9_+-]+)", cls)
                self._pre_lang = m.group(1) if m else ""
                self._pre_buffer = []
            return

        if t == "code":
            self._code_depth += 1
            if self._pre_depth > 0:
                if not self._pre_lang:
                    cls = attr_dict.get("class", "")
                    m = re.search(r"(?:language-|lang-)([a-zA-Z0-9_+-]+)", cls)
                    if m:
                        self._pre_lang = m.group(1)
            else:
                self._code_buffer = []
            return

        if self._pre_depth > 0:
            return

        if t == "table":
            self._in_table = True
            self._table_rows = []
            self._row_has_header = []
            return
        if self._in_table:
            if t == "tr":
                self._current_row = []
                self._cell_is_header = False
            elif t in ("th", "td"):
                self._in_cell = True
                self._cell_buffer = []
                if t == "th":
                    self._cell_is_header = True
            elif t == "br" and self._in_cell:
                self._cell_buffer.append(" ")
            return

        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(t[1])
            self._emit("\n\n" + ("#" * level) + " ")
        elif t == "br":
            self._emit("\n")
        elif t == "hr":
            self._emit("\n\n---\n\n")
        elif t in ("p", "div", "section"):
            self._emit("\n\n")
        elif t == "blockquote":
            self._blockquote_depth += 1
            self._emit("\n\n> ")
        elif t in ("ul", "ol"):
            self._list_stack.append((t, 0))
            if len(self._list_stack) == 1:
                self._emit("\n")
        elif t == "li":
            if self._list_stack:
                ltype, count = self._list_stack[-1]
                count += 1
                self._list_stack[-1] = (ltype, count)
                indent = "  " * (len(self._list_stack) - 1)
                bullet = f"{count}. " if ltype == "ol" else "- "
                self._emit(f"\n{indent}{bullet}")
            else:
                self._emit("\n- ")
        elif t in ("strong", "b"):
            self._emit("**")
        elif t in ("em", "i"):
            self._emit("*")
        elif t == "a":
            href = attr_dict.get("href", "").strip()
            if href and not href.startswith("#") and not href.lower().startswith("javascript:"):
                self._in_link = True
                self._link_href = href
                self._link_text = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
            if not self.title and self._title_parts:
                self.title = re.sub(r"\s+", " ", "".join(self._title_parts)).strip()

        if self._skip_stack:
            if t == self._skip_stack[-1]:
                self._skip_stack.pop()
            elif t in self._skip_stack:
                while self._skip_stack and self._skip_stack[-1] != t:
                    self._skip_stack.pop()
                if self._skip_stack:
                    self._skip_stack.pop()
            return

        if t == "code":
            if self._code_depth > 0:
                self._code_depth -= 1
                if self._pre_depth == 0:
                    code_txt = "".join(self._code_buffer).strip()
                    self._code_buffer = []
                    if code_txt:
                        self._emit(f"`{code_txt}`")
            return

        if t == "pre":
            if self._pre_depth > 0:
                self._pre_depth -= 1
                if self._pre_depth == 0:
                    code_block = "".join(self._pre_buffer).strip("\n")
                    lang = self._pre_lang
                    self._pre_buffer = []
                    self._pre_lang = ""
                    if code_block.strip():
                        self._emit(f"\n\n```{lang}\n{code_block}\n```\n\n")
            return

        if self._pre_depth > 0:
            return

        if self._in_table:
            if t in ("th", "td") and self._in_cell:
                cell_txt = re.sub(r"\s+", " ", "".join(self._cell_buffer)).strip()
                cell_txt = cell_txt.replace("|", "\\|")
                self._current_row.append(cell_txt)
                self._in_cell = False
                self._cell_buffer = []
            elif t == "tr":
                if self._current_row:
                    self._table_rows.append(self._current_row)
                    self._row_has_header.append(self._cell_is_header)
                    self._current_row = []
            elif t == "table":
                self._in_table = False
                if self._table_rows:
                    col_count = max(len(r) for r in self._table_rows)
                    md_lines = ["\n\n"]
                    for idx, row in enumerate(self._table_rows):
                        padded = row + [""] * (col_count - len(row))
                        md_lines.append("| " + " | ".join(padded) + " |\n")
                        if idx == 0:
                            md_lines.append("| " + " | ".join(["---"] * col_count) + " |\n")
                    md_lines.append("\n")
                    self._emit("".join(md_lines))
                self._table_rows = []
                self._row_has_header = []
            return

        if t == "a" and self._in_link:
            label = re.sub(r"\s+", " ", "".join(self._link_text)).strip()
            href = self._link_href
            self._in_link = False
            self._link_href = ""
            self._link_text = []
            if label:
                self._emit(f"[{label}]({href})")
            return

        if t in ("strong", "b"):
            self._emit("**")
        elif t in ("em", "i"):
            self._emit("*")
        elif t in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "section"):
            self._emit("\n\n")
        elif t == "blockquote":
            if self._blockquote_depth > 0:
                self._blockquote_depth -= 1
            self._emit("\n\n")
        elif t in ("ul", "ol"):
            if self._list_stack:
                self._list_stack.pop()
            if not self._list_stack:
                self._emit("\n\n")
        elif t in ("main", "article"):
            if self._main_depth > 0:
                self._main_depth -= 1
        elif t == "body":
            if self._body_depth > 0:
                self._body_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        if self._skip_stack:
            return
        if self._pre_depth > 0:
            self._pre_buffer.append(data)
            return
        if self._code_depth > 0:
            self._code_buffer.append(data)
            return
        cleaned = re.sub(r"[ \t\r\n]+", " ", data)
        if cleaned == " " and self._blockquote_depth == 0:
            self._emit(" ")
            return
        if cleaned.strip():
            self._emit(cleaned)

    def get_markdown(self) -> str:
        main_text = self._finalize("".join(self._main_chunks))
        if main_text:
            return main_text
        return self._finalize("".join(self._body_chunks))

    @staticmethod
    def _finalize(raw_md: str) -> str:
        lines = [line.rstrip() for line in raw_md.splitlines()]
        joined = "\n".join(lines)
        joined = re.sub(r"\n{3,}", "\n\n", joined)
        joined = re.sub(r"\*\*\s*\*\*", "", joined)
        return joined.strip()


def detect_spa_shell(raw_html: str, markdown_text: str) -> bool:
    word_count = len(markdown_text.split())
    if word_count >= 80:
        return False
    lower = raw_html.lower()
    indicators = (
        'id="root"',
        "id='root'",
        'id="__next"',
        "id='__next'",
        'id="app"',
        "id='app'",
        'id="___gatsby"',
        "id='___gatsby'",
        "window.__initial_state__",
        "enable javascript",
    )
    if any(ind in lower for ind in indicators):
        return True
    if re.search(r"<noscript[^>]*>.*?(javascript|enable|browser|required).*?</noscript>", lower, re.S):
        return True
    return False


def decode_http_body(raw_bytes: bytes, headers: Any) -> str:
    encoding_hdr = ""
    content_type_hdr = ""
    if headers is not None:
        encoding_hdr = str(headers.get("Content-Encoding", "")).lower()
        content_type_hdr = str(headers.get("Content-Type", ""))

    data = raw_bytes
    if "gzip" in encoding_hdr or data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except Exception:
            pass

    charset = "utf-8"
    m = re.search(r"charset=([a-zA-Z0-9._-]+)", content_type_hdr, re.I)
    if m:
        charset = m.group(1).strip("\"'")
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def http_fetch(
    url: str,
    timeout: int = 20,
    user_agent: str = DEFAULT_USER_AGENT,
    accept: str = "text/markdown, text/html;q=0.9, application/xhtml+xml;q=0.8, */*;q=0.5",
) -> Tuple[int, str, str, bytes, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": accept,
            "Accept-Encoding": "gzip",
        },
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        status = getattr(resp, "status", None) or resp.getcode() or 200
        final_url = normalize_url(resp.geturl()) or url
        content_type = str(resp.headers.get("Content-Type", "")).split(";")[0].strip().lower()
        raw_bytes = resp.read()
        return int(status), final_url, content_type, raw_bytes, resp.headers


def extract_urls_from_text(text: str, base_url: str) -> List[str]:
    candidates: List[str] = []
    for m in re.finditer(r"\[[^\]]*\]\(([^)\s]+)", text):
        candidates.append(m.group(1))
    for m in re.finditer(r"https?://[^\s<>\"')\]]+", text):
        candidates.append(m.group(0).rstrip(".,;:"))
    normalized: List[str] = []
    seen: Set[str] = set()
    for raw in candidates:
        norm = normalize_url(raw, base=base_url)
        if norm and norm not in seen:
            seen.add(norm)
            normalized.append(norm)
    return normalized


def local_xml_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def parse_sitemap_xml(
    sitemap_url: str,
    timeout: int,
    user_agent: str,
    visited_sitemaps: Set[str],
    child_budget: List[int],
) -> List[str]:
    if sitemap_url in visited_sitemaps or child_budget[0] <= 0:
        return []
    visited_sitemaps.add(sitemap_url)
    try:
        status, _, _, raw_bytes, headers = http_fetch(
            sitemap_url, timeout=timeout, user_agent=user_agent, accept="application/xml, text/xml, */*"
        )
        if status >= 400:
            return []
        if sitemap_url.endswith(".gz") or raw_bytes[:2] == b"\x1f\x8b":
            try:
                raw_bytes = gzip.decompress(raw_bytes)
            except Exception:
                pass
        xml_text = decode_http_body(raw_bytes, headers)
        root = ET.fromstring(xml_text)
    except Exception:
        return []

    root_tag = local_xml_tag(root.tag)
    urls: List[str] = []
    if root_tag == "sitemapindex":
        for child in root:
            if local_xml_tag(child.tag) != "sitemap":
                continue
            for sub in child:
                if local_xml_tag(sub.tag) == "loc" and sub.text:
                    if child_budget[0] <= 0:
                        break
                    child_budget[0] -= 1
                    child_url = normalize_url(sub.text.strip(), base=sitemap_url)
                    if child_url:
                        urls.extend(
                            parse_sitemap_xml(
                                child_url, timeout, user_agent, visited_sitemaps, child_budget
                            )
                        )
    elif root_tag == "urlset":
        for child in root:
            if local_xml_tag(child.tag) != "url":
                continue
            for sub in child:
                if local_xml_tag(sub.tag) == "loc" and sub.text:
                    loc_url = normalize_url(sub.text.strip(), base=sitemap_url)
                    if loc_url:
                        urls.append(loc_url)
    return urls


def looks_like_api_spec(url: str, content_type: str, text: str) -> bool:
    path_lower = urllib.parse.urlsplit(url).path.lower()
    is_api_ext = path_lower.endswith((".json", ".yaml", ".yml", ".graphql", ".gql"))
    is_api_ct = any(
        ct in content_type for ct in ("application/json", "application/yaml", "text/yaml", "application/x-yaml", "application/openapi")
    )
    if not (is_api_ext or is_api_ct):
        return False
    stripped = text.lstrip()
    if stripped.startswith("<"):
        return False
    sample = stripped[:8192]
    if is_api_ct or path_lower.endswith(".json"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                if any(k in obj for k in ("openapi", "swagger", "__schema")):
                    return True
                if isinstance(obj.get("data"), dict) and "__schema" in obj["data"]:
                    return True
                info = obj.get("info")
                if isinstance(info, dict) and ("_postman_id" in info or "getpostman.com" in str(info.get("schema", ""))):
                    return True
                if "paths" in obj and isinstance(obj.get("paths"), dict):
                    return True
        except Exception:
            pass
    lower_sample = sample.lower()
    markers = ("openapi:", "swagger:", "paths:", '"openapi"', '"swagger"', '"__schema"', '"_postman_id"')
    return any(m in lower_sample for m in markers)


def next_manifest_source_id(manifest: Dict[str, Any]) -> str:
    max_num = 0
    for src in manifest.get("sources", []):
        if not isinstance(src, dict):
            continue
        m = re.match(r"^S(\d+)$", str(src.get("id", "")))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"S{max_num + 1}"


def next_web_file_seq(out_dir: Path, state: Dict[str, Any]) -> int:
    max_seq = len(state.get("fetched", {}))
    if out_dir.is_dir():
        for entry in out_dir.iterdir():
            m = re.match(r"^(\d+)-", entry.name)
            if m:
                max_seq = max(max_seq, int(m.group(1)))
    return max_seq + 1


def register_web_source_in_manifest(
    manifest_path: Optional[Path],
    url: str,
    final_url: str,
    title: str,
    file_path: Path,
    word_count: int,
    needs_js: bool,
    fetched_at: str,
) -> str:
    if manifest_path is None:
        return "S_WEB"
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
    existing_idx: Optional[int] = None
    for idx, src in enumerate(sources):
        if isinstance(src, dict) and src.get("url") == url:
            existing_idx = idx
            break

    if existing_idx is not None:
        source_id = str(sources[existing_idx].get("id") or next_manifest_source_id(manifest))
        entry = dict(sources[existing_idx])
    else:
        source_id = next_manifest_source_id(manifest)
        entry = {"id": source_id, "added_at": now}

    entry.update(
        {
            "id": source_id,
            "type": "web",
            "title": title or url,
            "url": url,
            "final_url": final_url,
            "file": str(file_path),
            "word_count": word_count,
            "needs_js_rendering": needs_js,
            "fetched_at": fetched_at,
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


def enqueue_url(
    state: Dict[str, Any],
    seen: Set[str],
    url: str,
    depth: int,
    source: str,
) -> bool:
    if not url or url in seen:
        return False
    if is_pdf_url(url):
        add_discovered_pdf(state, url, source)
        return False
    if is_asset_url(url):
        return False
    state.setdefault("pending", []).append({"url": url, "depth": depth, "source": source})
    seen.add(url)
    return True


def cmd_discover(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser()
    state = load_or_init_state(state_path)
    seen = seen_url_set(state)

    if args.same_domain:
        state["scope_prefixes"] = []
        state["same_domain"] = True
    elif args.scope_prefix:
        for p in args.scope_prefix:
            norm_p = normalize_url(p)
            if norm_p and norm_p not in state.setdefault("scope_prefixes", []):
                state["scope_prefixes"].append(norm_p)
            if norm_p:
                dom = urllib.parse.urlsplit(norm_p).netloc
                if dom and dom not in state.setdefault("allowed_domains", []):
                    state["allowed_domains"].append(dom)

    added_seeds: List[str] = []
    for raw_u in args.url or []:
        norm_u = normalize_url(raw_u)
        if not norm_u:
            continue
        if norm_u not in state.setdefault("seeds", []):
            state["seeds"].append(norm_u)
        prefix, netloc = derive_scope_prefix(norm_u)
        if netloc not in state.setdefault("allowed_domains", []):
            state["allowed_domains"].append(netloc)
        if not args.same_domain and not state.get("same_domain") and not args.scope_prefix:
            if prefix not in state.setdefault("scope_prefixes", []):
                state["scope_prefixes"].append(prefix)
        if enqueue_url(state, seen, norm_u, depth=0, source="seed"):
            added_seeds.append(norm_u)

    origins: List[str] = []
    origin_prefixes: Dict[str, Set[str]] = {}
    for seed in state.get("seeds", []):
        parts = urllib.parse.urlsplit(seed)
        if parts.scheme and parts.netloc:
            origin = f"{parts.scheme}://{parts.netloc}"
            if origin not in origins:
                origins.append(origin)
            pref, _ = derive_scope_prefix(seed)
            origin_prefixes.setdefault(origin, set()).add(pref)
    for dom in state.get("allowed_domains", []):
        if not any(o.endswith(f"://{dom}") for o in origins):
            origins.append(f"https://{dom}")

    scope_prefixes = state.get("scope_prefixes", [])
    allowed_domains = state.get("allowed_domains", [])
    same_domain_mode = bool(args.same_domain or state.get("same_domain"))

    llms_hits: List[str] = []
    sitemap_urls_added = 0
    llms_urls_added = 0
    probed_apis: List[str] = []
    robots_sitemaps: List[str] = []

    for origin in origins:
        candidate_sitemaps: List[str] = []
        robots_url = f"{origin}/robots.txt"
        try:
            st, _, ct, raw_b, hdrs = http_fetch(
                robots_url, timeout=args.timeout, accept="text/plain, */*"
            )
            if st < 400 and "html" not in ct:
                robots_txt = decode_http_body(raw_b, hdrs)
                for line in robots_txt.splitlines():
                    m = re.match(r"^\s*Sitemap:\s*(\S+)", line, re.I)
                    if m:
                        sm_u = normalize_url(m.group(1), base=origin)
                        if sm_u and sm_u not in candidate_sitemaps:
                            candidate_sitemaps.append(sm_u)
                            robots_sitemaps.append(sm_u)
        except Exception:
            pass

        llms_candidates: List[str] = [f"{origin}/llms.txt", f"{origin}/llms-full.txt"]
        for pref in sorted(origin_prefixes.get(origin, set())):
            if pref != f"{origin}/":
                llms_candidates.append(f"{pref}llms.txt")
                llms_candidates.append(f"{pref}llms-full.txt")

        checked_llms: Set[str] = set()
        for llms_u in llms_candidates:
            norm_llms = normalize_url(llms_u)
            if not norm_llms or norm_llms in checked_llms:
                continue
            checked_llms.add(norm_llms)
            try:
                st, final_u, ct, raw_b, hdrs = http_fetch(
                    norm_llms, timeout=args.timeout, accept="text/plain, text/markdown, */*"
                )
                if st == 200 and ct not in ("text/html", "application/xhtml+xml"):
                    body_txt = decode_http_body(raw_b, hdrs)
                    head_lower = body_txt.lstrip()[:200].lower()
                    if head_lower.startswith(("<!doctype html", "<html")):
                        continue
                    llms_hits.append(final_u)
                    if final_u not in seen:
                        state.setdefault("pending", []).append(
                            {"url": final_u, "depth": 0, "source": "llms.txt"}
                        )
                        seen.add(final_u)
                        llms_urls_added += 1
                    for link in extract_urls_from_text(body_txt, final_u):
                        if is_in_scope(link, scope_prefixes, allowed_domains, same_domain_mode):
                            if enqueue_url(state, seen, link, depth=0, source="llms.txt"):
                                llms_urls_added += 1
            except Exception:
                continue

        for fallback_sm in (f"{origin}/sitemap.xml", f"{origin}/sitemap_index.xml"):
            if fallback_sm not in candidate_sitemaps:
                candidate_sitemaps.append(fallback_sm)

        visited_sitemaps: Set[str] = set()
        child_budget = [MAX_CHILD_SITEMAPS]
        for sm_url in candidate_sitemaps:
            for loc_u in parse_sitemap_xml(
                sm_url, args.timeout, DEFAULT_USER_AGENT, visited_sitemaps, child_budget
            ):
                if is_in_scope(loc_u, scope_prefixes, allowed_domains, same_domain_mode):
                    if enqueue_url(state, seen, loc_u, depth=0, source="sitemap"):
                        sitemap_urls_added += 1

        if args.probe_api:
            for api_path in API_PROBE_PATHS:
                probe_u = f"{origin}{api_path}"
                try:
                    st, final_u, ct, raw_b, hdrs = http_fetch(
                        probe_u,
                        timeout=args.timeout,
                        accept="application/json, application/yaml, text/yaml, */*",
                    )
                    if st == 200:
                        txt = decode_http_body(raw_b, hdrs)
                        if looks_like_api_spec(final_u, ct, txt):
                            add_discovered_api_spec(state, final_u, origin, content_type=ct)
                            probed_apis.append(final_u)
                except Exception:
                    continue

    stats = recompute_stats(state)
    write_json_atomic(state_path, state)

    out = {
        "state": str(state_path),
        "added_seeds": added_seeds,
        "robots_sitemaps": robots_sitemaps,
        "llms_txt_hits": llms_hits,
        "llms_urls_added": llms_urls_added,
        "sitemap_urls_added": sitemap_urls_added,
        "probed_api_specs": probed_apis,
        "discovered_pdfs_count": len(state.get("discovered_pdfs", [])),
        "discovered_api_specs_count": len(state.get("discovered_api_specs", [])),
        "stats": stats,
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_crawl(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser()
    state = load_or_init_state(state_path)
    out_dir = Path(args.out_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(args.manifest).expanduser() if args.manifest else None

    seen_hashes: Dict[str, str] = {}
    for u, info in state.get("fetched", {}).items():
        if isinstance(info, dict) and info.get("sha256"):
            seen_hashes[str(info["sha256"])] = u

    already_seen = seen_url_set(state)
    scope_prefixes = state.get("scope_prefixes", [])
    allowed_domains = state.get("allowed_domains", [])
    same_domain_mode = bool(state.get("same_domain"))

    batch_size = max(1, int(args.batch_size))
    max_depth = int(args.max_depth)
    delay = max(0.0, float(args.delay))

    processed = 0
    fetched_batch = 0
    failed_batch = 0
    skipped_batch = 0
    enqueued_batch = 0
    next_seq = next_web_file_seq(out_dir, state)

    while state.get("pending") and processed < batch_size:
        item = state["pending"].pop(0)
        if not isinstance(item, dict) or not item.get("url"):
            continue
        url = str(item["url"])
        depth = int(item.get("depth", 0))
        source_ref = str(item.get("source", ""))

        if url in state.get("fetched", {}) or url in state.get("skipped", {}) or url in state.get("failed", {}):
            continue

        processed += 1

        if is_pdf_url(url):
            add_discovered_pdf(state, url, source_ref or url)
            state.setdefault("skipped", {})[url] = {
                "reason": "pdf_delegated",
                "depth": depth,
                "skipped_at": utc_now_iso(),
            }
            skipped_batch += 1
            recompute_stats(state)
            write_json_atomic(state_path, state)
            continue

        if processed > 1 and delay > 0:
            time.sleep(delay)

        try:
            http_status, final_url, content_type, raw_bytes, headers = http_fetch(
                url,
                timeout=args.timeout,
                user_agent=args.user_agent,
            )
        except urllib.error.HTTPError as exc:
            state.setdefault("failed", {})[url] = {
                "error": f"HTTP {exc.code}: {exc.reason}",
                "status": exc.code,
                "depth": depth,
                "failed_at": utc_now_iso(),
            }
            failed_batch += 1
            recompute_stats(state)
            write_json_atomic(state_path, state)
            continue
        except Exception as exc:
            state.setdefault("failed", {})[url] = {
                "error": str(exc),
                "status": None,
                "depth": depth,
                "failed_at": utc_now_iso(),
            }
            failed_batch += 1
            recompute_stats(state)
            write_json_atomic(state_path, state)
            continue

        if content_type == "application/pdf" or is_pdf_url(final_url):
            add_discovered_pdf(state, final_url, url)
            state.setdefault("skipped", {})[url] = {
                "reason": "pdf_delegated",
                "final_url": final_url,
                "depth": depth,
                "skipped_at": utc_now_iso(),
            }
            skipped_batch += 1
            recompute_stats(state)
            write_json_atomic(state_path, state)
            continue

        raw_text = decode_http_body(raw_bytes, headers)

        if looks_like_api_spec(final_url, content_type, raw_text):
            api_dir = (out_dir.parent / "api") if out_dir.name == "web" else out_dir
            api_dir.mkdir(parents=True, exist_ok=True)
            ext = posixpath.splitext(urllib.parse.urlsplit(final_url).path)[1].lower()
            if ext not in (".json", ".yaml", ".yml", ".graphql", ".gql"):
                ext = ".yaml" if "yaml" in content_type else ".json"
            api_file = api_dir / f"{url_to_slug(final_url)}{ext}"
            api_file.write_text(raw_text, encoding="utf-8")
            add_discovered_api_spec(
                state, final_url, url, content_type=content_type, saved_path=str(api_file)
            )
            state.setdefault("skipped", {})[url] = {
                "reason": "api_spec_delegated",
                "final_url": final_url,
                "saved_path": str(api_file),
                "depth": depth,
                "skipped_at": utc_now_iso(),
            }
            skipped_batch += 1
            recompute_stats(state)
            write_json_atomic(state_path, state)
            continue

        norm_body = re.sub(r"\s+", " ", raw_text).strip()
        body_hash = hashlib.sha256(norm_body.encode("utf-8")).hexdigest()
        if body_hash in seen_hashes:
            state.setdefault("skipped", {})[url] = {
                "reason": "duplicate",
                "duplicate_of": seen_hashes[body_hash],
                "depth": depth,
                "skipped_at": utc_now_iso(),
            }
            skipped_batch += 1
            recompute_stats(state)
            write_json_atomic(state_path, state)
            continue

        path_lower = urllib.parse.urlsplit(final_url).path.lower()
        is_plain_or_md = content_type in ("text/markdown", "text/plain") or path_lower.endswith(
            (".md", ".txt")
        )

        if is_plain_or_md:
            markdown_body = raw_text.strip()
            m_title = re.search(r"^#\s+(.+)$", markdown_body, re.M)
            title = m_title.group(1).strip() if m_title else url_to_slug(final_url)
            raw_links = extract_urls_from_text(raw_text, final_url)
            needs_js = False
        else:
            parser = HtmlToMarkdownParser()
            try:
                parser.feed(raw_text)
                parser.close()
            except Exception:
                pass
            markdown_body = parser.get_markdown()
            title = parser.title or url_to_slug(final_url)
            raw_links = parser.links
            needs_js = detect_spa_shell(raw_text, markdown_body)

        links_discovered = 0
        for raw_link in raw_links:
            norm_link = normalize_url(raw_link, base=final_url)
            if not norm_link:
                continue
            if not is_in_scope(norm_link, scope_prefixes, allowed_domains, same_domain_mode):
                continue
            if is_pdf_url(norm_link):
                add_discovered_pdf(state, norm_link, final_url)
                links_discovered += 1
                continue
            if is_asset_url(norm_link):
                continue
            links_discovered += 1
            if depth + 1 <= max_depth and norm_link not in already_seen:
                state.setdefault("pending", []).append(
                    {"url": norm_link, "depth": depth + 1, "source": final_url}
                )
                already_seen.add(norm_link)
                enqueued_batch += 1

        word_count = len(markdown_body.split())
        fetched_at = utc_now_iso()
        file_slug = url_to_slug(final_url, title)
        out_file = out_dir / f"{next_seq:03d}-{file_slug}.md"
        next_seq += 1

        source_id = register_web_source_in_manifest(
            manifest_path=manifest_path,
            url=url,
            final_url=final_url,
            title=title,
            file_path=out_file,
            word_count=word_count,
            needs_js=needs_js,
            fetched_at=fetched_at,
        )

        frontmatter = "\n".join(
            [
                "---",
                f"source_id: {source_id}",
                f"url: {json.dumps(url)}",
                f"final_url: {json.dumps(final_url)}",
                f"title: {json.dumps(title)}",
                f"fetched_at: {fetched_at}",
                f"http_status: {http_status}",
                f"word_count: {word_count}",
                f"needs_js_rendering: {'true' if needs_js else 'false'}",
                f"links_discovered: {links_discovered}",
                "---",
                "",
            ]
        )
        out_file.write_text(frontmatter + markdown_body + "\n", encoding="utf-8")

        state.setdefault("fetched", {})[url] = {
            "source_id": source_id,
            "final_url": final_url,
            "title": title,
            "file": str(out_file),
            "sha256": body_hash,
            "http_status": http_status,
            "word_count": word_count,
            "needs_js_rendering": needs_js,
            "links_discovered": links_discovered,
            "fetched_at": fetched_at,
            "depth": depth,
        }
        seen_hashes[body_hash] = url
        fetched_batch += 1

        recompute_stats(state)
        write_json_atomic(state_path, state)

    stats = recompute_stats(state)
    write_json_atomic(state_path, state)
    remaining_pending = len(state.get("pending", []))

    summary = {
        "state": str(state_path),
        "batch_processed": processed,
        "fetched_this_batch": fetched_batch,
        "failed_this_batch": failed_batch,
        "skipped_this_batch": skipped_batch,
        "enqueued_this_batch": enqueued_batch,
        "remaining_pending": remaining_pending,
        "complete": remaining_pending == 0,
        "stats": stats,
    }
    print(json.dumps(summary, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser()
    if not state_path.is_file():
        print(f"Error: crawl state file not found: {state_path}", file=sys.stderr)
        return 1
    state = json.loads(state_path.read_text(encoding="utf-8"))
    stats = recompute_stats(state)
    needs_js_urls = [
        u
        for u, info in state.get("fetched", {}).items()
        if isinstance(info, dict) and info.get("needs_js_rendering")
    ]
    out = {
        "topic": state.get("topic", ""),
        "stats": stats,
        "remaining_pending": len(state.get("pending", [])),
        "complete": len(state.get("pending", [])) == 0,
        "needs_js_rendering_urls": needs_js_urls,
        "discovered_pdfs": state.get("discovered_pdfs", []),
        "discovered_api_specs": state.get("discovered_api_specs", []),
        "failed": state.get("failed", {}),
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_add_urls(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser()
    state = load_or_init_state(state_path)
    seen = seen_url_set(state)
    added: List[str] = []
    for raw_u in args.url or []:
        norm_u = normalize_url(raw_u)
        if not norm_u:
            continue
        if enqueue_url(state, seen, norm_u, depth=int(args.depth), source="manual"):
            added.append(norm_u)
    stats = recompute_stats(state)
    write_json_atomic(state_path, state)
    out = {
        "state": str(state_path),
        "added_urls": added,
        "stats": stats,
        "complete": len(state.get("pending", [])) == 0,
    }
    print(json.dumps(out, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Recursive web discovery and crawling CLI.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_disc = subparsers.add_parser("discover", help="Discover URLs via seeds, robots.txt, llms.txt, sitemaps, and API probes")
    p_disc.add_argument("--state", required=True, help="Path to crawl-state.json")
    p_disc.add_argument("--url", action="append", default=[], help="Seed URL (repeatable)")
    p_disc.add_argument("--scope-prefix", action="append", default=[], help="Scope URL prefix (repeatable)")
    p_disc.add_argument("--same-domain", action="store_true", help="Allow all URLs within seed domains")
    p_disc.add_argument("--probe-api", action="store_true", help="Probe standard OpenAPI/Swagger endpoints")
    p_disc.add_argument("--timeout", type=int, default=15, help="HTTP timeout in seconds")

    p_crawl = subparsers.add_parser("crawl", help="Crawl up to --batch-size pending URLs in BFS order")
    p_crawl.add_argument("--state", required=True, help="Path to crawl-state.json")
    p_crawl.add_argument("--out-dir", required=True, help="Output directory for extracted Markdown pages")
    p_crawl.add_argument("--manifest", default=None, help="Optional path to sources-manifest.json")
    p_crawl.add_argument("--batch-size", type=int, default=25, help="Max URLs to process in this batch")
    p_crawl.add_argument("--max-depth", type=int, default=5, help="Maximum BFS link depth")
    p_crawl.add_argument("--delay", type=float, default=0.25, help="Delay between requests in seconds")
    p_crawl.add_argument("--timeout", type=int, default=20, help="HTTP timeout in seconds")
    p_crawl.add_argument("--user-agent", default=DEFAULT_USER_AGENT, help="HTTP User-Agent header")

    p_stat = subparsers.add_parser("status", help="Print crawl state summary JSON")
    p_stat.add_argument("--state", required=True, help="Path to crawl-state.json")

    p_add = subparsers.add_parser("add-urls", help="Manually enqueue unseen URLs into pending")
    p_add.add_argument("--state", required=True, help="Path to crawl-state.json")
    p_add.add_argument("--url", action="append", required=True, help="URL to add (repeatable)")
    p_add.add_argument("--depth", type=int, default=0, help="Depth for added URLs")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "discover":
        return cmd_discover(args)
    if args.command == "crawl":
        return cmd_crawl(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "add-urls":
        return cmd_add_urls(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
