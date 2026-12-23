#!/usr/bin/env python3
"""Lossless API specification parser for OpenAPI 3.x, Swagger 2.0, Postman v2.x, and GraphQL."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple


HTTP_METHODS = ("get", "post", "put", "patch", "delete", "options", "head", "trace")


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


def load_spec_file(spec_path: Path) -> Tuple[str, Any]:
    ext = spec_path.suffix.lower()
    raw_text = spec_path.read_text(encoding="utf-8")
    if ext in (".graphql", ".gql"):
        return "graphql_sdl_raw", raw_text
    if ext in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore[import-not-found]

            return "structured", yaml.safe_load(raw_text)
        except ImportError:
            ruby_cmd = [
                "ruby",
                "-rdate",
                "-ryaml",
                "-rjson",
                "-e",
                "puts JSON.generate(YAML.safe_load(File.read(ARGV[0]), permitted_classes: [Date, Time], aliases: true))",
                str(spec_path),
            ]
            proc = subprocess.run(ruby_cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Failed to convert YAML via ruby ({proc.returncode}): {proc.stderr.strip()}"
                )
            return "structured", json.loads(proc.stdout)
    try:
        return "structured", json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Failed to parse JSON spec {spec_path}: {exc}") from exc


def resolve_json_pointer(root: Any, ref: str) -> Any:
    if not ref.startswith("#"):
        return None
    pointer = ref[1:]
    if not pointer or pointer == "/":
        return root
    if pointer.startswith("/"):
        pointer = pointer[1:]
    cur = root
    for raw_seg in pointer.split("/"):
        seg = urllib.parse.unquote(raw_seg).replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict):
            if seg in cur:
                cur = cur[seg]
            else:
                return None
        elif isinstance(cur, list):
            try:
                cur = cur[int(seg)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return cur


def deref(obj: Any, root: Any, seen: Optional[FrozenSet[str]] = None) -> Any:
    if not isinstance(obj, dict):
        return obj
    ref = obj.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#"):
        return obj
    active = seen or frozenset()
    if ref in active:
        return {"$circular_ref": ref}
    target = resolve_json_pointer(root, ref)
    if target is None:
        return {"$unresolved_ref": ref}
    resolved = deref(target, root, active | {ref})
    if isinstance(resolved, dict):
        merged = dict(resolved)
        for k, v in obj.items():
            if k != "$ref" and k not in merged:
                merged[k] = v
        merged.setdefault("_ref_name", ref.rsplit("/", 1)[-1])
        return merged
    return resolved


def format_schema_type(schema: Any, root: Any, seen: Optional[FrozenSet[str]] = None) -> str:
    if not isinstance(schema, dict):
        return "any"
    active = seen or frozenset()
    if "$circular_ref" in schema:
        return f"circular({schema['$circular_ref'].rsplit('/', 1)[-1]})"
    if "$ref" in schema:
        ref = str(schema["$ref"])
        ref_name = ref.rsplit("/", 1)[-1]
        if ref in active:
            return f"{ref_name} (circular)"
        return ref_name
    if "_ref_name" in schema and not any(k in schema for k in ("type", "properties", "items")):
        return str(schema["_ref_name"])

    for comb in ("allOf", "oneOf", "anyOf"):
        if isinstance(schema.get(comb), list):
            parts = [format_schema_type(s, root, active) for s in schema[comb]]
            return f"{comb}({', '.join(parts)})"

    raw_type = schema.get("type")
    if isinstance(raw_type, list):
        base_type = " | ".join(str(t) for t in raw_type)
    elif raw_type:
        base_type = str(raw_type)
    elif "properties" in schema:
        base_type = "object"
    elif "items" in schema:
        base_type = "array"
    else:
        base_type = "any"

    if base_type == "array" and "items" in schema:
        item_type = format_schema_type(schema["items"], root, active)
        base_type = f"array<{item_type}>"

    fmt = schema.get("format")
    if fmt:
        base_type = f"{base_type}({fmt})"
    if schema.get("nullable"):
        base_type = f"{base_type} | null"
    return base_type


def schema_constraints(schema: Dict[str, Any]) -> str:
    notes: List[str] = []
    if "enum" in schema and isinstance(schema["enum"], list):
        vals = ", ".join(json.dumps(v) for v in schema["enum"][:20])
        if len(schema["enum"]) > 20:
            vals += ", ..."
        notes.append(f"enum: [{vals}]")
    for key in (
        "default",
        "pattern",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minItems",
        "maxItems",
    ):
        if key in schema:
            notes.append(f"{key}={schema[key]}")
    return "; ".join(notes)


def extract_schema_properties(
    schema: Any, root: Any, seen: Optional[FrozenSet[str]] = None
) -> List[Dict[str, Any]]:
    active = seen or frozenset()
    resolved = deref(schema, root, active)
    if not isinstance(resolved, dict):
        return []
    props_out: List[Dict[str, Any]] = []

    if isinstance(resolved.get("allOf"), list):
        for sub in resolved["allOf"]:
            props_out.extend(extract_schema_properties(sub, root, active))

    raw_props = resolved.get("properties")
    req_set = set(resolved.get("required", []) or [])
    if isinstance(raw_props, dict):
        for prop_name, prop_schema in raw_props.items():
            prop_resolved = deref(prop_schema, root, active)
            if not isinstance(prop_resolved, dict):
                prop_resolved = {}
            props_out.append(
                {
                    "name": str(prop_name),
                    "type": format_schema_type(prop_schema, root, active),
                    "required": prop_name in req_set,
                    "description": str(prop_resolved.get("description", "") or "").strip(),
                    "constraints": schema_constraints(prop_resolved),
                }
            )
    return props_out


def merge_parameters(
    path_params: List[Any], op_params: List[Any], root: Any
) -> List[Dict[str, Any]]:
    merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
    order: List[Tuple[str, str]] = []
    for raw_p in list(path_params or []) + list(op_params or []):
        p = deref(raw_p, root)
        if not isinstance(p, dict):
            continue
        name = str(p.get("name", ""))
        loc = str(p.get("in", ""))
        key = (name, loc)
        if key not in merged:
            order.append(key)
        merged[key] = p

    out: List[Dict[str, Any]] = []
    for key in order:
        p = merged[key]
        schema = p.get("schema") if isinstance(p.get("schema"), dict) else p
        type_str = format_schema_type(schema, root)
        out.append(
            {
                "name": str(p.get("name", "")),
                "in": str(p.get("in", "")),
                "required": bool(p.get("required", False)) or p.get("in") == "path",
                "type": type_str,
                "description": str(p.get("description", "") or "").strip(),
            }
        )
    return out


def parse_openapi_like(data: Dict[str, Any]) -> Dict[str, Any]:
    is_oas3 = "openapi" in data
    spec_type = "openapi3" if is_oas3 else "swagger2"
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    title = str(info.get("title") or "Untitled API")
    version = str(info.get("version") or "unknown")
    description = str(info.get("description") or "").strip()

    servers: List[Dict[str, str]] = []
    if is_oas3:
        for srv in data.get("servers", []) or []:
            if isinstance(srv, dict) and srv.get("url"):
                servers.append(
                    {
                        "url": str(srv["url"]),
                        "description": str(srv.get("description") or "").strip(),
                    }
                )
    else:
        host = str(data.get("host") or "")
        base_path = str(data.get("basePath") or "")
        schemes = data.get("schemes") or (["https"] if host else [])
        if host:
            for sch in schemes:
                servers.append({"url": f"{sch}://{host}{base_path}", "description": ""})
        elif base_path:
            servers.append({"url": base_path, "description": ""})

    raw_sec_schemes = (
        (data.get("components") or {}).get("securitySchemes", {})
        if is_oas3
        else data.get("securityDefinitions", {})
    )
    auth_schemes: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw_sec_schemes, dict):
        for s_name, s_obj in raw_sec_schemes.items():
            s_res = deref(s_obj, data)
            if isinstance(s_res, dict):
                auth_schemes[str(s_name)] = s_res

    global_security = data.get("security") or []

    def format_sec_list(sec_list: Any) -> str:
        if sec_list is None:
            sec_list = global_security
        if not sec_list:
            return "None"
        parts: List[str] = []
        for req in sec_list:
            if isinstance(req, dict):
                if not req:
                    parts.append("optional")
                else:
                    for k, scopes in req.items():
                        sc = f" ({', '.join(scopes)})" if scopes else ""
                        parts.append(f"{k}{sc}")
        return "; ".join(parts) if parts else "None"

    def parse_path_map(path_map: Any, is_webhook: bool = False) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        if not isinstance(path_map, dict):
            return entries
        for path_str, raw_item in path_map.items():
            item = deref(raw_item, data)
            if not isinstance(item, dict):
                continue
            path_params = item.get("parameters") if isinstance(item.get("parameters"), list) else []
            for method in HTTP_METHODS:
                if method not in item:
                    continue
                op = deref(item[method], data)
                if not isinstance(op, dict):
                    continue
                op_params = op.get("parameters") if isinstance(op.get("parameters"), list) else []
                merged_params = merge_parameters(path_params, op_params, data)

                req_bodies: List[Dict[str, str]] = []
                if is_oas3 and "requestBody" in op:
                    rb = deref(op["requestBody"], data)
                    if isinstance(rb, dict):
                        rb_desc = str(rb.get("description") or "").strip()
                        rb_req = bool(rb.get("required", False))
                        content = rb.get("content") if isinstance(rb.get("content"), dict) else {}
                        for ct, media in content.items():
                            m_res = deref(media, data) if isinstance(media, dict) else {}
                            sch = m_res.get("schema") if isinstance(m_res, dict) else None
                            req_bodies.append(
                                {
                                    "content_type": str(ct),
                                    "schema": format_schema_type(sch, data),
                                    "required": "yes" if rb_req else "no",
                                    "description": rb_desc,
                                }
                            )
                elif not is_oas3:
                    consumes = op.get("consumes") or data.get("consumes") or ["application/json"]
                    for p in merged_params:
                        if p["in"] == "body":
                            raw_match = next(
                                (
                                    deref(rp, data)
                                    for rp in (list(path_params) + list(op_params))
                                    if isinstance(deref(rp, data), dict)
                                    and deref(rp, data).get("in") == "body"
                                    and deref(rp, data).get("name") == p["name"]
                                ),
                                {},
                            )
                            req_bodies.append(
                                {
                                    "content_type": ", ".join(str(c) for c in consumes),
                                    "schema": format_schema_type(raw_match.get("schema"), data),
                                    "required": "yes" if p["required"] else "no",
                                    "description": p["description"],
                                }
                            )
                        elif p["in"] == "formData":
                            req_bodies.append(
                                {
                                    "content_type": "formData",
                                    "schema": f"{p['name']}: {p['type']}",
                                    "required": "yes" if p["required"] else "no",
                                    "description": p["description"],
                                }
                            )

                responses: List[Dict[str, str]] = []
                raw_resps = op.get("responses") if isinstance(op.get("responses"), dict) else {}
                for status_code, raw_resp in raw_resps.items():
                    resp = deref(raw_resp, data)
                    if not isinstance(resp, dict):
                        continue
                    r_desc = str(resp.get("description") or "").strip()
                    if is_oas3:
                        content = resp.get("content") if isinstance(resp.get("content"), dict) else {}
                        if content:
                            schema_parts = []
                            for ct, media in content.items():
                                m_res = deref(media, data) if isinstance(media, dict) else {}
                                sch = m_res.get("schema") if isinstance(m_res, dict) else None
                                schema_parts.append(f"{ct}: {format_schema_type(sch, data)}")
                            schema_str = "; ".join(schema_parts)
                        else:
                            schema_str = "-"
                    else:
                        sch = resp.get("schema")
                        schema_str = format_schema_type(sch, data) if sch else "-"
                    responses.append(
                        {
                            "status": str(status_code),
                            "description": r_desc,
                            "schema": schema_str,
                        }
                    )

                op_tags = [str(t) for t in (op.get("tags") or ["General"])]
                entries.append(
                    {
                        "method": method.upper(),
                        "path": str(path_str),
                        "operation_id": str(op.get("operationId") or ""),
                        "summary": str(op.get("summary") or "").strip(),
                        "description": str(op.get("description") or "").strip(),
                        "deprecated": bool(op.get("deprecated", False)),
                        "tags": op_tags,
                        "auth": format_sec_list(op.get("security")),
                        "parameters": merged_params,
                        "request_bodies": req_bodies,
                        "responses": responses,
                        "is_webhook": is_webhook,
                    }
                )
        return entries

    endpoints = parse_path_map(data.get("paths"), is_webhook=False)
    webhooks = parse_path_map(data.get("webhooks"), is_webhook=True)

    raw_schemas = (
        (data.get("components") or {}).get("schemas", {})
        if is_oas3
        else data.get("definitions", {})
    )
    schemas: List[Dict[str, Any]] = []
    if isinstance(raw_schemas, dict):
        for s_name, s_obj in raw_schemas.items():
            s_res = deref(s_obj, data)
            if not isinstance(s_res, dict):
                continue
            schemas.append(
                {
                    "name": str(s_name),
                    "kind": format_schema_type(s_obj, data),
                    "description": str(s_res.get("description") or "").strip(),
                    "constraints": schema_constraints(s_res),
                    "properties": extract_schema_properties(s_obj, data, frozenset({f"#/{'components/schemas' if is_oas3 else 'definitions'}/{s_name}"})),
                }
            )

    declared_tags = [
        str(t["name"]) for t in (data.get("tags") or []) if isinstance(t, dict) and t.get("name")
    ]
    all_tags = list(dict.fromkeys(declared_tags + [t for ep in endpoints for t in ep["tags"]]))

    return {
        "spec_type": spec_type,
        "title": title,
        "version": version,
        "description": description,
        "servers": servers,
        "auth_schemes": auth_schemes,
        "global_security": format_sec_list(global_security),
        "tags": all_tags,
        "endpoints": endpoints,
        "webhooks": webhooks,
        "schemas": schemas,
    }


def postman_url_to_str(url_obj: Any) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    if isinstance(url_obj, str):
        return url_obj, [], []
    if not isinstance(url_obj, dict):
        return "", [], []
    raw = str(url_obj.get("raw") or "")
    if not raw:
        host = url_obj.get("host") or []
        path = url_obj.get("path") or []
        host_str = ".".join(host) if isinstance(host, list) else str(host)
        path_str = "/".join(path) if isinstance(path, list) else str(path)
        proto = str(url_obj.get("protocol") or "https")
        raw = f"{proto}://{host_str}/{path_str}" if host_str else f"/{path_str}"
    queries = url_obj.get("query") if isinstance(url_obj.get("query"), list) else []
    variables = url_obj.get("variable") if isinstance(url_obj.get("variable"), list) else []
    return raw, queries, variables


def parse_postman(data: Dict[str, Any]) -> Dict[str, Any]:
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    title = str(info.get("name") or "Postman Collection")
    version = str(info.get("version") or "postman-v2")
    description = str(info.get("description") or "").strip()

    auth_schemes: Dict[str, Any] = {}
    if isinstance(data.get("auth"), dict) and data["auth"].get("type"):
        auth_schemes[str(data["auth"]["type"])] = data["auth"]

    endpoints: List[Dict[str, Any]] = []
    tags_seen: List[str] = []

    def walk_items(items: Any, folder_path: List[str]) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "Unnamed")
            if isinstance(item.get("item"), list):
                walk_items(item["item"], folder_path + [name])
                continue
            req = item.get("request")
            if not isinstance(req, dict):
                continue
            tag = " / ".join(folder_path) if folder_path else "General"
            if tag not in tags_seen:
                tags_seen.append(tag)
            method = str(req.get("method") or "GET").upper()
            raw_url, queries, path_vars = postman_url_to_str(req.get("url"))
            req_path = urllib.parse.urlsplit(raw_url).path or raw_url

            params: List[Dict[str, Any]] = []
            for pv in path_vars:
                if isinstance(pv, dict):
                    params.append(
                        {
                            "name": str(pv.get("key") or ""),
                            "in": "path",
                            "required": True,
                            "type": "string",
                            "description": str(pv.get("description") or pv.get("value") or ""),
                        }
                    )
            for q in queries:
                if isinstance(q, dict):
                    params.append(
                        {
                            "name": str(q.get("key") or ""),
                            "in": "query",
                            "required": not bool(q.get("disabled", False)),
                            "type": "string",
                            "description": str(q.get("description") or q.get("value") or ""),
                        }
                    )
            for hdr in req.get("header") or []:
                if isinstance(hdr, dict):
                    params.append(
                        {
                            "name": str(hdr.get("key") or ""),
                            "in": "header",
                            "required": not bool(hdr.get("disabled", False)),
                            "type": "string",
                            "description": str(hdr.get("description") or hdr.get("value") or ""),
                        }
                    )

            req_auth = req.get("auth")
            if isinstance(req_auth, dict) and req_auth.get("type"):
                auth_name = str(req_auth["type"])
                auth_schemes.setdefault(auth_name, req_auth)
            else:
                auth_name = ", ".join(auth_schemes.keys()) if auth_schemes else "Inherited/None"

            req_bodies: List[Dict[str, str]] = []
            body = req.get("body")
            if isinstance(body, dict) and body.get("mode"):
                mode = str(body["mode"])
                sample = ""
                if mode == "raw":
                    sample = str(body.get("raw") or "")[:400]
                elif mode in ("urlencoded", "formdata") and isinstance(body.get(mode), list):
                    keys = [str(f.get("key", "")) for f in body[mode] if isinstance(f, dict)]
                    sample = ", ".join(keys)
                elif mode == "graphql" and isinstance(body.get("graphql"), dict):
                    sample = str(body["graphql"].get("query") or "")[:400]
                req_bodies.append(
                    {
                        "content_type": mode,
                        "schema": sample.replace("\n", " ") or mode,
                        "required": "yes",
                        "description": "",
                    }
                )

            responses: List[Dict[str, str]] = []
            for resp in item.get("response") or []:
                if isinstance(resp, dict):
                    code = str(resp.get("code") or resp.get("status") or "example")
                    r_name = str(resp.get("name") or "")
                    r_body = str(resp.get("body") or "")[:200].replace("\n", " ")
                    responses.append(
                        {
                            "status": code,
                            "description": r_name,
                            "schema": r_body or "-",
                        }
                    )

            endpoints.append(
                {
                    "method": method,
                    "path": req_path,
                    "full_url": raw_url,
                    "operation_id": name,
                    "summary": name,
                    "description": str(req.get("description") or "").strip(),
                    "deprecated": False,
                    "tags": [tag],
                    "auth": auth_name,
                    "parameters": params,
                    "request_bodies": req_bodies,
                    "responses": responses,
                    "is_webhook": False,
                }
            )

    walk_items(data.get("item"), [])
    return {
        "spec_type": "postman",
        "title": title,
        "version": version,
        "description": description,
        "servers": [],
        "auth_schemes": auth_schemes,
        "global_security": ", ".join(auth_schemes.keys()) if auth_schemes else "None",
        "tags": tags_seen,
        "endpoints": endpoints,
        "webhooks": [],
        "schemas": [],
    }


def format_gql_introspection_type(t_obj: Any) -> str:
    if not isinstance(t_obj, dict):
        return "Any"
    kind = t_obj.get("kind")
    name = t_obj.get("name")
    of_type = t_obj.get("ofType")
    if kind == "NON_NULL":
        return f"{format_gql_introspection_type(of_type)}!"
    if kind == "LIST":
        return f"[{format_gql_introspection_type(of_type)}]"
    return str(name or "Any")


def parse_graphql_introspection(data: Dict[str, Any]) -> Dict[str, Any]:
    schema = data["__schema"] if "__schema" in data else data["data"]["__schema"]
    q_name = (schema.get("queryType") or {}).get("name")
    m_name = (schema.get("mutationType") or {}).get("name")
    s_name = (schema.get("subscriptionType") or {}).get("name")

    root_map: Dict[str, str] = {}
    if q_name:
        root_map[str(q_name)] = "Query"
    if m_name:
        root_map[str(m_name)] = "Mutation"
    if s_name:
        root_map[str(s_name)] = "Subscription"

    endpoints: List[Dict[str, Any]] = []
    schemas: List[Dict[str, Any]] = []
    tags: List[str] = []

    for t in schema.get("types") or []:
        if not isinstance(t, dict):
            continue
        t_name = str(t.get("name") or "")
        if not t_name or t_name.startswith("__"):
            continue
        kind = str(t.get("kind") or "")
        t_desc = str(t.get("description") or "").strip()

        if t_name in root_map:
            root_kind = root_map[t_name]
            if root_kind not in tags:
                tags.append(root_kind)
            for field in t.get("fields") or []:
                if not isinstance(field, dict):
                    continue
                f_name = str(field.get("name") or "")
                params = []
                for arg in field.get("args") or []:
                    if not isinstance(arg, dict):
                        continue
                    params.append(
                        {
                            "name": str(arg.get("name") or ""),
                            "in": "arg",
                            "required": format_gql_introspection_type(arg.get("type")).endswith("!"),
                            "type": format_gql_introspection_type(arg.get("type")),
                            "description": str(arg.get("description") or "").strip(),
                        }
                    )
                ret_type = format_gql_introspection_type(field.get("type"))
                endpoints.append(
                    {
                        "method": root_kind.upper(),
                        "path": f"{root_kind}.{f_name}",
                        "operation_id": f_name,
                        "summary": f"{root_kind}.{f_name} -> {ret_type}",
                        "description": str(field.get("description") or "").strip(),
                        "deprecated": bool(field.get("isDeprecated", False)),
                        "tags": [root_kind],
                        "auth": "Schema-level",
                        "parameters": params,
                        "request_bodies": [],
                        "responses": [
                            {
                                "status": "return",
                                "description": str(field.get("deprecationReason") or ""),
                                "schema": ret_type,
                            }
                        ],
                        "is_webhook": False,
                    }
                )
            continue

        props: List[Dict[str, Any]] = []
        for field in t.get("fields") or []:
            if isinstance(field, dict):
                props.append(
                    {
                        "name": str(field.get("name") or ""),
                        "type": format_gql_introspection_type(field.get("type")),
                        "required": format_gql_introspection_type(field.get("type")).endswith("!"),
                        "description": str(field.get("description") or "").strip(),
                        "constraints": "deprecated" if field.get("isDeprecated") else "",
                    }
                )
        for inp in t.get("inputFields") or []:
            if isinstance(inp, dict):
                props.append(
                    {
                        "name": str(inp.get("name") or ""),
                        "type": format_gql_introspection_type(inp.get("type")),
                        "required": format_gql_introspection_type(inp.get("type")).endswith("!"),
                        "description": str(inp.get("description") or "").strip(),
                        "constraints": f"default={inp['defaultValue']}" if inp.get("defaultValue") is not None else "",
                    }
                )
        for ev in t.get("enumValues") or []:
            if isinstance(ev, dict):
                props.append(
                    {
                        "name": str(ev.get("name") or ""),
                        "type": "enum_value",
                        "required": False,
                        "description": str(ev.get("description") or "").strip(),
                        "constraints": "deprecated" if ev.get("isDeprecated") else "",
                    }
                )
        for pt in t.get("possibleTypes") or []:
            if isinstance(pt, dict):
                props.append(
                    {
                        "name": str(pt.get("name") or ""),
                        "type": "union_member",
                        "required": False,
                        "description": "",
                        "constraints": "",
                    }
                )

        schemas.append(
            {
                "name": t_name,
                "kind": f"graphql {kind.lower()}",
                "description": t_desc,
                "constraints": "",
                "properties": props,
            }
        )

    return {
        "spec_type": "graphql_introspection",
        "title": "GraphQL API",
        "version": "introspection",
        "description": "",
        "servers": [],
        "auth_schemes": {},
        "global_security": "None",
        "tags": tags,
        "endpoints": endpoints,
        "webhooks": [],
        "schemas": schemas,
    }


def strip_graphql_comments(sdl: str) -> str:
    out: List[str] = []
    i = 0
    n = len(sdl)
    while i < n:
        if sdl.startswith('"""', i):
            end = sdl.find('"""', i + 3)
            if end == -1:
                out.append(sdl[i:])
                break
            out.append(sdl[i : end + 3])
            i = end + 3
        elif sdl[i] == '"':
            j = i + 1
            while j < n:
                if sdl[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if sdl[j] == '"':
                    j += 1
                    break
                j += 1
            out.append(sdl[i:j])
            i = j
        elif sdl[i] == "#":
            nl = sdl.find("\n", i)
            if nl == -1:
                break
            out.append("\n")
            i = nl + 1
        else:
            out.append(sdl[i])
            i += 1
    return "".join(out)


def split_top_level_gql_fields(block: str) -> List[str]:
    fields: List[str] = []
    buf: List[str] = []
    paren = 0
    bracket = 0
    i = 0
    n = len(block)
    while i < n:
        ch = block[i]
        if block.startswith('"""', i):
            end = block.find('"""', i + 3)
            seg = block[i : (n if end == -1 else end + 3)]
            buf.append(seg)
            i += len(seg)
            continue
        if ch == '"':
            j = i + 1
            while j < n:
                if block[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if block[j] == '"':
                    j += 1
                    break
                j += 1
            buf.append(block[i:j])
            i = j
            continue
        if ch == "(":
            paren += 1
        elif ch == ")" and paren > 0:
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]" and bracket > 0:
            bracket -= 1
        elif ch in "\n," and paren == 0 and bracket == 0:
            part = "".join(buf).strip()
            if part:
                fields.append(part)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        fields.append(tail)
    return fields


def parse_graphql_sdl(sdl_text: str, stem: str) -> Dict[str, Any]:
    cleaned = strip_graphql_comments(sdl_text)
    root_names = {"query": "Query", "mutation": "Mutation", "subscription": "Subscription"}
    m_schema = re.search(r"\bschema\s*\{([^}]*)\}", cleaned, re.S)
    if m_schema:
        for line in m_schema.group(1).splitlines():
            m_root = re.match(r"^\s*(query|mutation|subscription)\s*:\s*([A-Za-z_][A-Za-z0-9_]*)", line)
            if m_root:
                root_names[m_root.group(1)] = m_root.group(2)

    reverse_roots = {v: k.capitalize() for k, v in root_names.items()}
    endpoints: List[Dict[str, Any]] = []
    schemas: List[Dict[str, Any]] = []
    tags: List[str] = []

    def_pattern = re.compile(
        r'(?:("""[\s\S]*?"""|"[^"\n]*")\s*)?'
        r"(?:extend\s+)?"
        r"\b(type|input|enum|interface|union|scalar)\s+"
        r"([A-Za-z_][A-Za-z0-9_]*)"
        r"(?:\s+implements\s+[^{]+)?"
        r"(?:\s*@[A-Za-z_][A-Za-z0-9_]*(?:\([^)]*\))?)*"
        r"\s*(\{|=\s*[^\n]+)?",
        re.M,
    )

    pos = 0
    n = len(cleaned)
    while pos < n:
        m = def_pattern.search(cleaned, pos)
        if not m:
            break
        doc_raw, kind, name, delim = m.group(1), m.group(2), m.group(3), (m.group(4) or "").strip()
        desc = doc_raw.strip('"').strip() if doc_raw else ""
        body_str = ""
        next_pos = m.end()

        if delim == "{":
            brace_depth = 1
            j = m.end()
            while j < n and brace_depth > 0:
                if cleaned[j] == "{":
                    brace_depth += 1
                elif cleaned[j] == "}":
                    brace_depth -= 1
                j += 1
            body_str = cleaned[m.end() : j - 1]
            next_pos = j
        elif delim.startswith("="):
            body_str = delim[1:].strip()

        pos = next_pos

        if kind == "union":
            members = [x.strip() for x in body_str.split("|") if x.strip()]
            schemas.append(
                {
                    "name": name,
                    "kind": "graphql union",
                    "description": desc,
                    "constraints": "",
                    "properties": [
                        {"name": mem, "type": "union_member", "required": False, "description": "", "constraints": ""}
                        for mem in members
                    ],
                }
            )
            continue

        if kind == "scalar":
            schemas.append(
                {
                    "name": name,
                    "kind": "graphql scalar",
                    "description": desc,
                    "constraints": "",
                    "properties": [],
                }
            )
            continue

        raw_entries = split_top_level_gql_fields(body_str)
        if kind == "enum":
            props = []
            for ev in raw_entries:
                ev_clean = re.sub(r'^("""[\s\S]*?"""|"[^"\n]*")\s*', "", ev).strip()
                ev_name = ev_clean.split()[0] if ev_clean else ev
                props.append(
                    {
                        "name": ev_name,
                        "type": "enum_value",
                        "required": False,
                        "description": "",
                        "constraints": "deprecated" if "@deprecated" in ev else "",
                    }
                )
            schemas.append(
                {
                    "name": name,
                    "kind": "graphql enum",
                    "description": desc,
                    "constraints": "",
                    "properties": props,
                }
            )
            continue

        is_root = kind == "type" and name in reverse_roots
        root_kind = reverse_roots.get(name, "")
        if is_root and root_kind not in tags:
            tags.append(root_kind)

        type_props: List[Dict[str, Any]] = []
        pending_doc = ""
        for entry in raw_entries:
            m_doc_only = re.match(r'^("""[\s\S]*?"""|"[^"\n]*")$', entry.strip())
            if m_doc_only:
                pending_doc = m_doc_only.group(1).strip('"').strip()
                continue
            m_field = re.match(
                r'^(?:("""[\s\S]*?"""|"[^"\n]*")\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(([\s\S]*?)\))?\s*:\s*([^@=\n]+)(.*)$',
                entry.strip(),
                re.S,
            )
            if not m_field:
                pending_doc = ""
                continue
            f_doc_raw, f_name, f_args_raw, f_ret, f_rest = m_field.groups()
            f_desc = (f_doc_raw.strip('"').strip() if f_doc_raw else pending_doc)
            pending_doc = ""
            f_ret_clean = re.sub(r"\s+", " ", f_ret).strip()
            is_dep = "@deprecated" in (f_rest or "")

            if is_root:
                params = []
                if f_args_raw:
                    for arg in split_top_level_gql_fields(f_args_raw):
                        m_arg = re.match(
                            r'^(?:("""[\s\S]*?"""|"[^"\n]*")\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*:\s*([^=]+?)(?:\s*=\s*(.+))?$',
                            arg.strip(),
                            re.S,
                        )
                        if m_arg:
                            a_doc, a_name, a_type, a_def = m_arg.groups()
                            a_type_clean = re.sub(r"\s+", " ", a_type).strip()
                            params.append(
                                {
                                    "name": a_name,
                                    "in": "arg",
                                    "required": a_type_clean.endswith("!") and not a_def,
                                    "type": a_type_clean,
                                    "description": a_doc.strip('"').strip() if a_doc else "",
                                }
                            )
                endpoints.append(
                    {
                        "method": root_kind.upper(),
                        "path": f"{root_kind}.{f_name}",
                        "operation_id": f_name,
                        "summary": f"{root_kind}.{f_name} -> {f_ret_clean}",
                        "description": f_desc,
                        "deprecated": is_dep,
                        "tags": [root_kind],
                        "auth": "Schema-level",
                        "parameters": params,
                        "request_bodies": [],
                        "responses": [{"status": "return", "description": "", "schema": f_ret_clean}],
                        "is_webhook": False,
                    }
                )
            else:
                type_props.append(
                    {
                        "name": f_name,
                        "type": f_ret_clean,
                        "required": f_ret_clean.endswith("!"),
                        "description": f_desc,
                        "constraints": "deprecated" if is_dep else "",
                    }
                )

        if not is_root:
            schemas.append(
                {
                    "name": name,
                    "kind": f"graphql {kind}",
                    "description": desc,
                    "constraints": "",
                    "properties": type_props,
                }
            )

    return {
        "spec_type": "graphql_sdl",
        "title": stem,
        "version": "sdl",
        "description": "",
        "servers": [],
        "auth_schemes": {},
        "global_security": "None",
        "tags": tags,
        "endpoints": endpoints,
        "webhooks": [],
        "schemas": schemas,
    }


def render_endpoint_detail(ep: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    dep_badge = " `[DEPRECATED]`" if ep.get("deprecated") else ""
    lines.append(f"#### `{ep['method']} {ep['path']}`{dep_badge}")
    lines.append("")
    if ep.get("operation_id"):
        lines.append(f"- **Operation ID**: `{ep['operation_id']}`")
    if ep.get("summary"):
        lines.append(f"- **Summary**: {ep['summary']}")
    if ep.get("auth"):
        lines.append(f"- **Auth**: {ep['auth']}")
    if ep.get("full_url"):
        lines.append(f"- **URL**: `{ep['full_url']}`")
    if ep.get("description"):
        lines.append("")
        lines.append(ep["description"])
    lines.append("")

    params = ep.get("parameters") or []
    if params:
        lines.append("**Parameters**")
        lines.append("")
        lines.append("| Name | In | Required | Type | Description |")
        lines.append("| --- | --- | --- | --- | --- |")
        for p in params:
            desc = str(p.get("description") or "").replace("\n", " ").replace("|", "\\|")
            lines.append(
                f"| `{p['name']}` | `{p['in']}` | {'yes' if p['required'] else 'no'} | `{p['type']}` | {desc} |"
            )
        lines.append("")

    req_bodies = ep.get("request_bodies") or []
    if req_bodies:
        lines.append("**Request Body**")
        lines.append("")
        lines.append("| Content-Type | Schema | Required | Description |")
        lines.append("| --- | --- | --- | --- |")
        for rb in req_bodies:
            desc = str(rb.get("description") or "").replace("\n", " ").replace("|", "\\|")
            lines.append(
                f"| `{rb['content_type']}` | `{rb['schema']}` | {rb['required']} | {desc} |"
            )
        lines.append("")

    responses = ep.get("responses") or []
    if responses:
        lines.append("**Responses**")
        lines.append("")
        lines.append("| Status | Schema | Description |")
        lines.append("| --- | --- | --- |")
        for r in responses:
            desc = str(r.get("description") or "").replace("\n", " ").replace("|", "\\|")
            sch = str(r.get("schema") or "-").replace("|", "\\|")
            lines.append(f"| `{r['status']}` | `{sch}` | {desc} |")
        lines.append("")

    return lines


def render_catalog_md(parsed: Dict[str, Any], source_id: str, now: str) -> str:
    endpoints = parsed.get("endpoints", [])
    webhooks = parsed.get("webhooks", [])
    schemas = parsed.get("schemas", [])

    lines: List[str] = [
        "---",
        f"source_id: {source_id}",
        f"spec_type: {parsed['spec_type']}",
        f"title: {json.dumps(parsed['title'])}",
        f"version: {json.dumps(parsed['version'])}",
        f"total_endpoints: {len(endpoints)}",
        f"total_schemas: {len(schemas)}",
        f"generated_at: {now}",
        "---",
        "",
        f"# API Catalog: {parsed['title']}",
        "",
        "## Overview",
        "",
        f"- **Source ID**: `{source_id}`",
        f"- **Spec Type**: `{parsed['spec_type']}`",
        f"- **Version**: `{parsed['version']}`",
        f"- **Total Endpoints**: {len(endpoints)}",
        f"- **Total Schemas / Types**: {len(schemas)}",
        f"- **Webhooks**: {len(webhooks)}",
        "",
    ]
    if parsed.get("description"):
        lines.append(parsed["description"])
        lines.append("")

    lines.append("## Authentication & Security Schemes")
    lines.append("")
    lines.append(f"- **Global Security**: {parsed.get('global_security', 'None')}")
    auth_schemes = parsed.get("auth_schemes") or {}
    if auth_schemes:
        lines.append("")
        lines.append("| Scheme | Type | Details |")
        lines.append("| --- | --- | --- |")
        for name, obj in auth_schemes.items():
            s_type = obj.get("type", "unknown") if isinstance(obj, dict) else "unknown"
            details_parts = []
            if isinstance(obj, dict):
                for k in ("scheme", "bearerFormat", "in", "name", "openIdConnectUrl"):
                    if obj.get(k):
                        details_parts.append(f"{k}={obj[k]}")
                if obj.get("flows"):
                    details_parts.append(f"flows={','.join(obj['flows'].keys())}")
            lines.append(f"| `{name}` | `{s_type}` | {', '.join(details_parts) or '-'} |")
    lines.append("")

    lines.append("## Servers / Base URLs")
    lines.append("")
    servers = parsed.get("servers") or []
    if servers:
        for srv in servers:
            desc = f" — {srv['description']}" if srv.get("description") else ""
            lines.append(f"- `{srv['url']}`{desc}")
    else:
        lines.append("- _No server URLs declared in spec._")
    lines.append("")

    lines.append("## Endpoint Matrix")
    lines.append("")
    if endpoints:
        lines.append("| Method | Path / Operation | Summary | Auth | Deprecated | Tags |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for ep in endpoints:
            summary = str(ep.get("summary") or ep.get("operation_id") or "-").replace("\n", " ").replace("|", "\\|")
            tags_str = ", ".join(ep.get("tags") or ["General"])
            lines.append(
                f"| `{ep['method']}` | `{ep['path']}` | {summary} | {ep.get('auth', 'None')} | "
                f"{'yes' if ep.get('deprecated') else 'no'} | {tags_str} |"
            )
    else:
        lines.append("_No endpoints found._")
    lines.append("")

    lines.append("## Detailed Endpoint Reference")
    lines.append("")
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for ep in endpoints:
        primary_tag = (ep.get("tags") or ["General"])[0]
        grouped.setdefault(primary_tag, []).append(ep)
    for tag, eps in grouped.items():
        lines.append(f"### {tag}")
        lines.append("")
        for ep in eps:
            lines.extend(render_endpoint_detail(ep))

    if webhooks:
        lines.append("## Webhooks")
        lines.append("")
        for wh in webhooks:
            lines.extend(render_endpoint_detail(wh))

    lines.append("## Schemas & Types")
    lines.append("")
    if schemas:
        for sch in schemas:
            lines.append(f"### `{sch['name']}` ({sch['kind']})")
            lines.append("")
            if sch.get("description"):
                lines.append(sch["description"])
                lines.append("")
            if sch.get("constraints"):
                lines.append(f"- **Constraints**: `{sch['constraints']}`")
                lines.append("")
            props = sch.get("properties") or []
            if props:
                lines.append("| Field | Type | Required | Constraints | Description |")
                lines.append("| --- | --- | --- | --- | --- |")
                for pr in props:
                    desc = str(pr.get("description") or "").replace("\n", " ").replace("|", "\\|")
                    cons = str(pr.get("constraints") or "").replace("\n", " ").replace("|", "\\|")
                    lines.append(
                        f"| `{pr['name']}` | `{pr['type']}` | {'yes' if pr['required'] else 'no'} | {cons} | {desc} |"
                    )
                lines.append("")
    else:
        lines.append("_No named schemas/types defined._")
        lines.append("")

    return "\n".join(lines)


def next_manifest_source_id(manifest: Dict[str, Any]) -> str:
    max_num = 0
    for src in manifest.get("sources", []):
        if not isinstance(src, dict):
            continue
        m = re.match(r"^S(\d+)$", str(src.get("id", "")))
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"S{max_num + 1}"


def peek_manifest_source_id(manifest_path: Optional[Path], spec_path: Path, digest: str) -> str:
    if not manifest_path or not manifest_path.is_file():
        return "S_API"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return "S_API"
    resolved_spec = str(spec_path.resolve())
    for src in manifest.get("sources", []):
        if not isinstance(src, dict):
            continue
        if (
            src.get("sha256") == digest
            or src.get("original_path") == resolved_spec
            or src.get("filename") == spec_path.name
        ):
            return str(src.get("id") or next_manifest_source_id(manifest))
    return next_manifest_source_id(manifest)


def register_api_in_manifest(
    manifest_path: Path,
    spec_path: Path,
    digest: str,
    inventory: Dict[str, Any],
    catalog_path: Path,
    inventory_path: Path,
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
    resolved_spec = str(spec_path.resolve())
    existing_idx: Optional[int] = None
    for idx, src in enumerate(sources):
        if not isinstance(src, dict):
            continue
        if (
            src.get("sha256") == digest
            or src.get("original_path") == resolved_spec
            or src.get("filename") == spec_path.name
        ):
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
            "type": "api_spec",
            "spec_type": inventory["spec_type"],
            "title": inventory["title"],
            "version": inventory["version"],
            "filename": spec_path.name,
            "original_path": resolved_spec,
            "file": str(spec_path),
            "sha256": digest,
            "total_endpoints": inventory["total_endpoints"],
            "total_schemas": inventory["total_schemas"],
            "catalog_path": str(catalog_path),
            "inventory_path": str(inventory_path),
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


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Parse OpenAPI, Swagger, Postman, or GraphQL specs into lossless Markdown + inventory JSON."
    )
    parser.add_argument("spec_path", help="Path to API specification file")
    parser.add_argument("--out-dir", required=True, help="Output base directory (writes into <out-dir>/<stem>/)")
    parser.add_argument("--manifest", default=None, help="Optional path to sources-manifest.json")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    spec_path = Path(args.spec_path).expanduser()
    if not spec_path.is_file():
        print(f"Error: spec file not found: {spec_path}", file=sys.stderr)
        return 1

    try:
        kind, payload = load_spec_file(spec_path)
    except Exception as exc:
        print(f"Error loading spec {spec_path}: {exc}", file=sys.stderr)
        return 1

    if kind == "graphql_sdl_raw":
        parsed = parse_graphql_sdl(str(payload), spec_path.stem)
    elif isinstance(payload, dict):
        if "openapi" in payload or "swagger" in payload:
            parsed = parse_openapi_like(payload)
        elif isinstance(payload.get("info"), dict) and (
            "_postman_id" in payload["info"]
            or "getpostman.com" in str(payload["info"].get("schema", ""))
        ):
            parsed = parse_postman(payload)
        elif "__schema" in payload or (
            isinstance(payload.get("data"), dict) and "__schema" in payload["data"]
        ):
            parsed = parse_graphql_introspection(payload)
        else:
            print(
                f"Error: unrecognized API spec structure in {spec_path}",
                file=sys.stderr,
            )
            return 1
    else:
        print(f"Error: spec payload must be a JSON/YAML object or GraphQL SDL: {spec_path}", file=sys.stderr)
        return 1

    out_base = Path(args.out_dir).expanduser()
    spec_out_dir = out_base / spec_path.stem
    spec_out_dir.mkdir(parents=True, exist_ok=True)
    catalog_path = spec_out_dir / "api-catalog.md"
    inventory_path = spec_out_dir / "api-inventory.json"
    manifest_path = Path(args.manifest).expanduser() if args.manifest else None

    digest = file_sha256(spec_path)
    source_id = peek_manifest_source_id(manifest_path, spec_path, digest)
    now = utc_now_iso()

    endpoints_list = []
    for ep in parsed["endpoints"]:
        if parsed["spec_type"].startswith("graphql"):
            endpoints_list.append(ep["path"])
        else:
            endpoints_list.append(f"{ep['method']} {ep['path']}")

    deprecated_count = sum(1 for ep in parsed["endpoints"] if ep.get("deprecated"))
    inventory: Dict[str, Any] = {
        "source_id": source_id,
        "spec_type": parsed["spec_type"],
        "title": parsed["title"],
        "version": parsed["version"],
        "total_endpoints": len(parsed["endpoints"]),
        "total_schemas": len(parsed["schemas"]),
        "deprecated_endpoints": deprecated_count,
        "webhooks_count": len(parsed.get("webhooks", [])),
        "tags": parsed["tags"],
        "auth_schemes": list((parsed.get("auth_schemes") or {}).keys()),
        "endpoints": endpoints_list,
    }

    if manifest_path is not None:
        source_id = register_api_in_manifest(
            manifest_path=manifest_path,
            spec_path=spec_path,
            digest=digest,
            inventory=inventory,
            catalog_path=catalog_path,
            inventory_path=inventory_path,
        )
        inventory["source_id"] = source_id

    catalog_md = render_catalog_md(parsed, source_id=source_id, now=now)
    catalog_path.write_text(catalog_md, encoding="utf-8")
    write_json_atomic(inventory_path, inventory)

    summary_out = {
        "source_id": source_id,
        "spec_path": str(spec_path),
        "spec_type": inventory["spec_type"],
        "title": inventory["title"],
        "version": inventory["version"],
        "total_endpoints": inventory["total_endpoints"],
        "total_schemas": inventory["total_schemas"],
        "deprecated_endpoints": inventory["deprecated_endpoints"],
        "catalog_path": str(catalog_path),
        "inventory_path": str(inventory_path),
    }
    print(json.dumps(summary_out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
