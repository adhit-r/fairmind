"""Proxy, firewall and gateway logs: which AI services the organisation's traffic reaches.

Works on any export that names the destination host: Zscaler, Netskope, Palo Alto, Squid,
an API gateway or CloudTrail-style JSON lines. JSON lines and CSV with a header also give
the user or client per request; plain text lines give request counts only.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Set

from . import asset
from .catalog import SERVICES, Service, ai_host, asset_kind, by_host

_HOST = re.compile(r"(?<![\w.-])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?![\w-])", re.I)
_USER_KEYS = ("user", "username", "user_name", "userName", "src_user", "login", "email", "client_ip", "src_ip", "source_ip", "clientIP")
_DEST_KEYS = ("destination_host", "dest_host", "dst_host", "hostname", "host", "destination_url", "dest_url", "request_url", "url", "uri", "domain", "dest", "destination")
MAX_UNKNOWN_HOSTS = 200
MAX_USERS_LISTED = 2000  # Shadow AI matches these against sign-ins; a log export rarely names more


def _user_of(row: Dict[str, Any]) -> Optional[str]:
    for k in _USER_KEYS:
        v = row.get(k)
        if isinstance(v, dict):  # e.g. CloudTrail userIdentity-style nesting
            v = v.get("arn") or v.get("userName")
        if v:
            return str(v)
    return None


def _destination_of(row: Dict[str, Any]) -> str:
    values = {re.sub(r"[^a-z0-9]", "", str(k).lower()): v for k, v in row.items()}
    for key in _DEST_KEYS:
        value = values.get(key.replace("_", ""))
        if isinstance(value, dict):
            value = _destination_of(value)
        if value:
            return str(value)
    return ""


def _rows(text: str) -> Iterable[tuple]:
    """(destination, user or None); unstructured lines have no destination field."""
    lines = text.splitlines()
    first = next((l for l in lines if l.strip()), "")
    if first.lstrip().startswith("{"):
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                yield line, None
                continue
            yield (_destination_of(row), _user_of(row)) if isinstance(row, dict) else (line, None)
        return
    if "," in first and not _HOST.search(first) and any(k.lower() in first.lower() for k in ("host", "url", "dest", "domain", "uri")):
        for row in csv.DictReader(io.StringIO(text)):
            yield _destination_of(row), _user_of(row)
        return
    for line in lines:
        yield line, None


def _service(host: str, extra: Optional[Dict[str, Service]]) -> Optional[Service]:
    """The catalogue's service for a host, else one the organisation added (extra: host -> its own tool)."""
    s = by_host(host)
    if s or not extra:
        return s
    parts = host.lower().rstrip(".").split(".")
    return next((extra[".".join(parts[i:])] for i in range(len(parts) - 1) if ".".join(parts[i:]) in extra), None)


def unknown_hosts(text: str, extra: Optional[Dict[str, Service]] = None) -> List[Dict[str, Any]]:
    """Hosts no service claims that look like AI (catalogue.ai_host), with request counts and who sent them."""
    found: Dict[str, Dict[str, Any]] = {}
    for line, user in _rows(text):
        for m in _HOST.finditer(line):
            h = m.group(0).lower()
            if _service(h, extra) or not ai_host(h):
                continue
            e = found.get(h)
            if e is None:
                if len(found) >= MAX_UNKNOWN_HOSTS:
                    continue
                e = found[h] = {"host": h, "requests": 0, "users": set()}
            e["requests"] += 1
            if user and len(e["users"]) < MAX_USERS_LISTED:
                e["users"].add(user)
    return [{**e, "users": sorted(e["users"])} for e in sorted(found.values(), key=lambda e: -e["requests"])]


def parse(text: str, extra: Optional[Dict[str, Service]] = None) -> List[Dict[str, Any]]:
    hits: Dict[str, int] = defaultdict(int)
    users: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    hosts: Dict[str, Set[str]] = defaultdict(set)
    total = 0
    for line, user in _rows(text):
        total += 1
        seen = set()
        for m in _HOST.finditer(line):
            s = _service(m.group(0), extra)
            if s and s.key not in seen:  # count a request once even if the host repeats in the line
                seen.add(s.key)
                hits[s.key] += 1
                hosts[s.key].add(m.group(0).lower())
                if user:
                    users[s.key][user] += 1
    by_key = {s.key: s for s in SERVICES} | {s.key: s for s in (extra or {}).values()}
    out = []
    for key, n in sorted(hits.items(), key=lambda kv: -kv[1]):
        s = by_key[key]
        per_user = users[key]
        u = sorted(per_user)
        out.append(
            asset(
                f"service:{key}",
                s.label,
                asset_kind(s),
                {
                    "vendor": s.vendor,
                    "category": s.category,
                    "requests": n,
                    "hosts": sorted(hosts[key]),
                    "distinct_users": len(u) if u else None,
                    "users": u[:MAX_USERS_LISTED],
                    "requests_by_user": {name: per_user[name] for name in u[:MAX_USERS_LISTED]},
                    "log_records_read": total,
                    "signal": "network traffic",
                },
                tier="low" if s.category == "dev" else "medium",
            )
        )
    return out
