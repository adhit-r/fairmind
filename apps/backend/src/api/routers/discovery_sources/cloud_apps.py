"""Microsoft Defender for Cloud Apps, Cloud Discovery: which AI services the organisation's traffic reaches,
and who reached them, as Cloud Discovery reports it over the last 30 days.

Read through Microsoft Graph (beta): uploadedStreams, then aggregatedAppsDetails(period=duration'P30D') per
stream, then the users of each app that matches the catalogue. config: tenant_id, client_id. token: the client
secret (application permission CloudApp-Discovery.Read.All, with admin consent). Apps the catalogue does not know
are kept for the unknown-app queue only when Microsoft files them under an AI category or they look like AI
(catalog.ai_looking, catalog.ai_host); every other app is never stored.

Cloud Discovery names the app from Microsoft's own catalogue and lists the people who reached it, but not which
account they used or how many requests each made. Shadow AI therefore treats this source as network-only: on its
own it makes a finding Likely, never Confirmed.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote

import httpx

from . import TIMEOUT_S, asset, get_json, microsoft_token, need, need_token, odata_pages
from .catalog import SERVICES, ai_host, ai_looking, asset_kind, by_app_name, by_host

GRAPH_BETA = "https://graph.microsoft.com/beta"
DISCOVERY = f"{GRAPH_BETA}/security/dataDiscovery/cloudAppDiscovery/uploadedStreams"
PERIOD = "P30D"  # Cloud Discovery offers 7, 30 or 90 days; 30 matches the other Shadow AI sources
MAX_STREAMS = 50
MAX_APPS = 20_000  # per stream, before matching; the catalogue keeps a few dozen at most
MAX_USERS = 2000  # per app and stream, as proxy logs cap it
_BY_KEY = {s.key: s for s in SERVICES}
_IP = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$|^[0-9a-f:]+:[0-9a-f:]*$", re.I)
_NOT_A_PERSON = {"anonymoususer", "unknown", ""}
# Microsoft's appCategory members for AI apps; the last three need the Prefer header below (an evolvable enum).
AI_CATEGORIES = {"generativeAi", "aiModelProvider", "mcpServer", "clientAiApp"}
PREFER = {"Prefer": "include-unknown-enum-members"}


def match(app: Dict[str, Any]):
    """The catalogue service a discovered app is: by one of its domains first, then by its name."""
    for d in app.get("domains") or []:
        s = by_host(str(d).lstrip("*.").split("/")[0])
        if s:
            return s
    return by_app_name(str(app.get("displayName") or ""))


def _domains(app: Dict[str, Any]) -> List[str]:
    return [str(d).lstrip("*.").split("/")[0].lower() for d in app.get("domains") or [] if d]


def unknown_reason(app: Dict[str, Any]) -> Optional[Tuple[str, Optional[str]]]:
    """Why an app the catalogue does not match belongs in the unknown-app queue: (reason, resembles), or None."""
    if match(app):
        return None
    if app.get("category") in AI_CATEGORIES:
        return "category", None
    looks = ai_looking(str(app.get("displayName") or ""))
    if looks:
        return looks
    return ("host", None) if any(ai_host(d) for d in _domains(app)) else None


def person(identifier: Any) -> Optional[str]:
    """A user identifier that names a person; anonymised names and addresses do not."""
    v = str(identifier or "").strip()
    return None if v.lower() in _NOT_A_PERSON or _IP.match(v) else v.lower()


def build(per_stream: List[Tuple[Dict[str, Any], List[Tuple[Dict[str, Any], List[str]]]]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """(stream, [(app, user identifiers)]) -> (discovered tools, facts). Pure, so tests feed it Microsoft's documented shapes."""
    people: Dict[str, Set[str]] = defaultdict(set)
    devices: Dict[str, int] = defaultdict(int)
    transactions: Dict[str, int] = defaultdict(int)
    apps: Dict[str, Set[str]] = defaultdict(set)
    streams: Dict[str, Set[str]] = defaultdict(set)
    unknown: Dict[str, Dict[str, Any]] = {}
    for stream, rows in per_stream:
        for app, users in rows:
            s = match(app)
            if not s:
                why = unknown_reason(app)
                if why:
                    name = str(app.get("displayName") or "").strip()
                    u = unknown.setdefault(name.lower(), {"name": name, "reason": why[0], "like": why[1], "hosts": set(), "users": set(), "devices": 0, "requests": 0})
                    u["hosts"] |= set(_domains(app)[:5])
                    u["devices"] += int(app.get("deviceCount") or 0)
                    u["requests"] += int(app.get("transactionCount") or 0)
                    if not stream.get("anonymizeUserData"):
                        u["users"] |= {p for p in map(person, users) if p}
                continue
            apps[s.key].add(str(app.get("displayName") or s.label))
            streams[s.key].add(str(stream.get("displayName") or stream.get("id")))
            devices[s.key] += int(app.get("deviceCount") or 0)
            transactions[s.key] += int(app.get("transactionCount") or 0)
            if not stream.get("anonymizeUserData"):
                people[s.key] |= {p for p in map(person, users) if p}
    tools, traffic = [], []
    for key in sorted(apps):
        s = _BY_KEY[key]
        meta: Dict[str, Any] = {"service": s.label, "vendor": s.vendor, "people": len(people[key]), "apps": sorted(apps[key]), "reports": sorted(streams[key])}
        if devices[key]:
            meta["devices"] = devices[key]
        if transactions[key]:
            meta["requests"] = transactions[key]
        tools.append(asset(f"service:{key}", s.label, asset_kind(s), meta))
        # Cloud Discovery gives no per-person count, so requests stay 0 and the page says "reached" instead.
        traffic += [{"device_id": None, "name": None, "user": u, "service": key, "requests": 0} for u in sorted(people[key])]
    facts: Dict[str, Any] = {"traffic": traffic}
    if unknown:
        facts["unknown_services"] = [{**u, "hosts": sorted(u["hosts"]), "users": sorted(u["users"])[:MAX_USERS]} for u in sorted(unknown.values(), key=lambda u: u["name"].lower())]
    return tools, facts


async def defender_cloud_apps(config: Dict[str, Any], token: Optional[str]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    tenant = need(config, "tenant_id", "Tenant ID")
    client_id = need(config, "client_id", "Application (client) ID")
    secret = need_token(token, "Client secret")
    vendor = "Defender for Cloud Apps"
    per_stream = []
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        bearer = await microsoft_token(client, tenant, client_id, secret, "https://graph.microsoft.com/.default")
        headers = {"Authorization": f"Bearer {bearer}", **PREFER}
        # The streams call takes no query options.
        streams = ((await get_json(client, DISCOVERY, vendor, headers=headers)) or {}).get("value") or []
        for stream in streams[:MAX_STREAMS]:
            base = f"{DISCOVERY}/{quote(str(stream['id']), safe='')}/microsoft.graph.security.aggregatedAppsDetails(period=duration'{PERIOD}')"
            rows = []
            for app in await odata_pages(client, base, vendor, MAX_APPS, headers=headers):
                if not match(app) and not unknown_reason(app):
                    continue
                users: List[str] = []
                if not stream.get("anonymizeUserData"):
                    found = await odata_pages(client, f"{base}/{quote(str(app['id']), safe='')}/users", vendor, MAX_USERS, headers=headers)
                    users = [u.get("userIdentifier") for u in found]
                rows.append((app, users))
            per_stream.append((stream, rows))
    return build(per_stream)
