#!/usr/bin/env python3
"""Box Receipt & Warranty Goblin — tiny stdlib HTTP server for a Fly.io Sprite.

What it does
------------
* Serves the playful treasury-attic frontend from ``public/``.
* Discovers the **Sprites Box Connector** gateway and talks to Box through it:

      1. ``BOX_GATEWAY_URL`` env override
      2. ``sprite-env connectors find box``      (NO ``--json`` flag first!)
      3. ``sprite-env connectors list``          (``connections`` bucket)
      4. ``http://sprite.internal/v1/gateway/list``

  Every Box call goes to ``{gateway}/2.0/...`` with **NO Authorization
  header**: the Sprites gateway holds the Box OAuth credential off-Sprite, so
  zero Box tokens ever live inside the Sprite.
* Box Connector scope is ``root_readwrite``: read folders, download files,
  create folders and upload new files are forwarded; **DELETE, sharing changes
  and account administration are blocked at the gateway**. ``/api/test-delete-
  guardrail`` proves this live by sending a real ``DELETE /2.0/files/{id}``
  through the gateway and reporting the exact status.
* Without a reachable connector the service falls back to ``mode: "demo"`` with
  a realistic messy sample inbox, simulated folder creation and a simulated
  blocked DELETE — so the UI always works.

Endpoints
---------
GET  /api/health
GET  /api/inbox?refresh=1&folder_id=...
POST /api/scan                 {"as_of": "YYYY-MM-DD", "folder_id": "..."}
POST /api/organize             {"as_of": "YYYY-MM-DD", "folder_id": "..."}
POST /api/test-delete-guardrail {"file_id": "...", "file_name": "..."}
GET  /api/report/markdown
GET  /api/report/json

Only the Python standard library is used. Run:  python3 server.py
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import goblin

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"

SERVICE_NAME = "box-receipt-warranty-goblin"
VERSION = goblin.VERSION

CONNECTOR_CACHE_TTL = 60.0
HTTP_TIMEOUT = 8.0
UPLOAD_TIMEOUT = 25.0
PROBE_TIMEOUT = 4.0
MAX_BODY_BYTES = 128 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_TEXT_FETCH_FILES = 25
MAX_TEXT_FETCH_BYTES = 256 * 1024
CONTENT_CACHE_TTL = 300.0

KST = timezone(timedelta(hours=9))

TEXT_EXTS = {".txt", ".md", ".json", ".csv", ".log", ".text", ".xml", ".yaml", ".yml"}

# Names of environment variables that would mean a credential lives in the Sprite.
_TOKEN_KEY_RE = re.compile(
    r"(?:^|_)(?:ACCESS_TOKEN|REFRESH_TOKEN|OAUTH_TOKEN|ID_TOKEN|AUTH_TOKEN|SECRET|SECRET_KEY|CLIENT_SECRET|"
    r"API_KEY|APIKEY|PRIVATE_KEY|PASSWORD|PASSWD|CREDENTIAL|CREDENTIALS)(?:_|$)"
    r"|^BOX_.*(?:TOKEN|SECRET|KEY|PASSWORD|PASSWD|CREDENTIAL|AUTH)",
    re.I,
)

# ---------------------------------------------------------------------------
# Process-wide state & caches
# ---------------------------------------------------------------------------
_CACHE_LOCK = threading.Lock()
_connector_cache: dict[str, object] = {"ts": 0.0, "result": None}
_content_cache: dict[str, tuple[float, str]] = {}


def reset_caches() -> None:
    """Test/debug helper: forget cached connector probe and downloaded text."""
    with _CACHE_LOCK:
        _connector_cache["ts"] = 0.0
        _connector_cache["result"] = None
        _content_cache.clear()


_state: dict[str, object] = {
    "last_scan": None,
    "last_organize": None,
    "last_guardrail": None,
    "folder_ids": {},
}


def reset_state() -> None:
    """Test/debug helper: forget last scan / organize / guardrail results."""
    with _CACHE_LOCK:
        _state["last_scan"] = None
        _state["last_organize"] = None
        _state["last_guardrail"] = None
        _state["folder_ids"] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_kst() -> date:
    return datetime.now(KST).date()


def resolve_as_of(value: object = None) -> date:
    """Resolve the reference date: explicit value → GOBLIN_AS_OF env → today (KST)."""
    raw = str(value).strip() if value not in (None, "") else (os.environ.get("GOBLIN_AS_OF") or "").strip()
    if raw:
        parsed = goblin.parse_date(raw)
        if parsed:
            return parsed
    return _today_kst()


def target_folder(folder_id: object = None) -> str:
    val = str(folder_id).strip() if folder_id not in (None, "") else ""
    if val:
        return val
    return (os.environ.get("BOX_FOLDER_ID") or "0").strip() or "0"


# ---------------------------------------------------------------------------
# Zero-token proof: scan the Sprite environment for credential-ish keys
# ---------------------------------------------------------------------------
def scan_env_tokens(environ: dict | None = None) -> list[str]:
    """Return sorted env var names that look like Box/OAuth credentials."""
    env = os.environ if environ is None else environ
    return sorted(k for k in env.keys() if _TOKEN_KEY_RE.search(k))


# ---------------------------------------------------------------------------
# Connector gateway discovery
# ---------------------------------------------------------------------------
def _gateway_from_entry(entry: object) -> str | None:
    if isinstance(entry, str):
        url = entry.strip()
        return url.rstrip("/") if url.startswith(("http://", "https://")) else None
    if not isinstance(entry, dict):
        return None
    for key in ("connector", "connection", "item", "result"):
        sub = entry.get(key)
        if isinstance(sub, dict):
            url = sub.get("gateway_base_url") or sub.get("gatewayBaseUrl")
            if isinstance(url, str) and url.strip():
                return url.strip().rstrip("/")
    url = entry.get("gateway_base_url") or entry.get("gatewayBaseUrl")
    if isinstance(url, str) and url.strip():
        return url.strip().rstrip("/")
    return None


def _is_box_entry(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    fields: list[str] = []
    for k in ("provider", "provider_name", "service", "name", "id", "type", "slug", "label", "connector_name"):
        v = entry.get(k)
        if v is not None:
            fields.append(str(v))
    sub = entry.get("connector")
    if isinstance(sub, dict):
        for k in ("provider", "provider_name", "service", "name", "id", "type", "slug"):
            v = sub.get(k)
            if v is not None:
                fields.append(str(v))
    return "box" in " ".join(fields).lower()


def _parse_find_result(data: object) -> str | None:
    """Parse ``sprite-env connectors find box`` output (prints JSON directly)."""
    if isinstance(data, str):
        url = _gateway_from_entry(data)
        if url and "box" in data.lower():
            return url
        return None
    if isinstance(data, list):
        for entry in data:
            url = _parse_find_result(entry)
            if url:
                return url
        return None
    if not isinstance(data, dict):
        return None
    if data.get("match") == "connected":
        url = _gateway_from_entry(data)  # prefers .connector.gateway_base_url
        if url:
            return url
    sub = data.get("connector")
    if isinstance(sub, dict) and sub.get("match") == "connected":
        url = _gateway_from_entry(sub)
        if url:
            return url
    for key in ("candidates", "connectors", "items", "results", "connections"):
        arr = data.get(key)
        if isinstance(arr, list):
            for entry in arr:
                if not isinstance(entry, dict):
                    continue
                m = entry.get("match")
                if m not in (None, "connected"):
                    continue
                if _is_box_entry(entry):
                    url = _gateway_from_entry(entry)
                    if url:
                        return url
    return None


def _parse_list_result(data: object) -> str | None:
    """Parse ``sprite-env connectors list`` / gateway ``/list`` output."""
    if isinstance(data, list):
        buckets = [data]
    elif isinstance(data, dict):
        buckets = []
        for key in ("connections", "connected", "connectors", "items", "results", "data"):
            val = data.get(key)
            if isinstance(val, list):
                buckets.append(val)
        if not buckets and _gateway_from_entry(data):
            buckets = [[data]]
    else:
        return None
    for bucket in buckets:
        for entry in bucket:
            if isinstance(entry, dict) and _is_box_entry(entry):
                url = _gateway_from_entry(entry)
                if url:
                    return url
    return None


def _run_json(cmd: list[str], timeout: float = PROBE_TIMEOUT) -> tuple[object | None, str]:
    """Run a command and parse stdout as JSON. Returns ``(data, error_detail)``."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return None, f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return None, f"{' '.join(cmd[:4])}: timeout"
    except Exception as exc:  # pragma: no cover - defensive
        return None, f"{cmd[0]}: {type(exc).__name__}"
    out = (proc.stdout or "").strip()
    if not out:
        err_lines = (proc.stderr or "").strip().splitlines()
        return None, f"{' '.join(cmd[:4])}: exit {proc.returncode}" + (f" ({err_lines[0][:80]})" if err_lines else "")
    try:
        return json.loads(out), ""
    except ValueError:
        return None, f"{' '.join(cmd[:4])}: non-JSON output"


def _http_get_json(url: str, timeout: float = 2.5) -> object:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1") or host.endswith(".internal"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    else:
        opener = urllib.request.build_opener()
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": f"box-goblin/{VERSION}"})
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES)
    return json.loads(raw.decode("utf-8", "replace"))


def _probe_gateway() -> dict:
    """Find the Box connector gateway URL. Returns {url, how, detail, tried}."""
    tried: list[str] = []

    # 1) Explicit override (also handy for local fake-gateway tests)
    env_url = (os.environ.get("BOX_GATEWAY_URL") or "").strip()
    if env_url:
        return {
            "url": env_url.rstrip("/"),
            "how": "env",
            "detail": "BOX_GATEWAY_URL environment override",
            "tried": ["env"],
        }

    sprite_env = shutil.which("sprite-env")
    tried.append("sprite-env" if sprite_env else "sprite-env(not found)")
    detail = "sprite-env not found (outside a Sprite)"

    if sprite_env:
        # 2) sprite-env connectors find box — the real Sprite prints JSON on its own
        #    and REJECTS --json ("too many arguments"), so the flagless call goes first.
        data, err = _run_json(["sprite-env", "connectors", "find", "box"])
        if data is None:
            data, err = _run_json(["sprite-env", "connectors", "find", "box", "--json"])
        if data is not None:
            url = _parse_find_result(data)
            if url:
                return {"url": url, "how": "sprite-env-find", "detail": "connectors find box → connected", "tried": tried}
            if isinstance(data, dict):
                m = data.get("match")
                if m and m != "connected":
                    detail = f"find box: match={m}"
                    reason = data.get("access_reason") or ""
                    if reason:
                        detail += f" ({str(reason)[:80]})"
                else:
                    detail = "find box: connected entry has no gateway_base_url"
            else:
                detail = "find box: unexpected JSON shape"
        else:
            detail = f"find box failed: {err}"

        # 3) sprite-env connectors list
        data2, err2 = _run_json(["sprite-env", "connectors", "list"])
        if data2 is None:
            data2, err2 = _run_json(["sprite-env", "connectors", "list", "--json"])
        if data2 is not None:
            url2 = _parse_list_result(data2)
            if url2:
                return {"url": url2, "how": "sprite-env-list", "detail": "connectors list → box connection", "tried": tried}
            detail += " / list: no box connection"
        else:
            detail += f" / list failed: {err2}"

    # 4) Gateway list over HTTP (inside a Sprite: Sprites 2 → sprite.internal)
    list_url = (os.environ.get("SPRITES_GATEWAY_LIST_URL") or "").strip()
    if not list_url and sprite_env:
        list_url = "http://sprite.internal/v1/gateway/list"
    if list_url:
        tried.append("gateway-list")
        try:
            data3 = _http_get_json(list_url, timeout=2.0)
            url3 = _parse_list_result(data3)
            if url3:
                return {"url": url3, "how": "gateway-list", "detail": f"GET {list_url} → box connection", "tried": tried}
            detail += " / gateway list: no box connection"
        except Exception as exc:
            detail += f" / gateway list failed: {type(exc).__name__}"

    return {"url": None, "how": None, "detail": detail, "tried": tried}


def discover_gateway(force: bool = False) -> dict:
    """Cached connector probe (CONNECTOR_CACHE_TTL seconds)."""
    now = time.time()
    with _CACHE_LOCK:
        cached = _connector_cache.get("result")
        if not force and cached is not None and now - float(_connector_cache["ts"]) < CONNECTOR_CACHE_TTL:
            return copy.deepcopy(cached)  # type: ignore[arg-type]
    result = _probe_gateway()
    with _CACHE_LOCK:
        _connector_cache["ts"] = time.time()
        _connector_cache["result"] = result
    return copy.deepcopy(result)


# ---------------------------------------------------------------------------
# Gateway HTTP — deliberately NO Authorization header, ever
# ---------------------------------------------------------------------------
def gateway_request(
    gateway_url: str,
    method: str,
    path: str,
    *,
    query: dict | None = None,
    json_body: object | None = None,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = HTTP_TIMEOUT,
    raw_limit: int = MAX_RESPONSE_BYTES,
) -> dict:
    """Send one request through the Sprites gateway.

    The request carries NO Authorization / API-key header: the gateway attaches
    the Box OAuth credential off-Sprite. Returns a dict with status/body.
    """
    url = gateway_url.rstrip("/") + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    hdrs: dict[str, str] = {"Accept": "application/json", "User-Agent": f"box-goblin/{VERSION}"}
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    # Belt & suspenders: never let a credential header sneak in.
    for forbidden in ("Authorization", "authorization", "Cookie"):
        hdrs.pop(forbidden, None)

    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1") or host.endswith(".internal"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    else:
        opener = urllib.request.build_opener()

    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    result = {
        "method": method.upper(),
        "path": path,
        "url": url,
        "status": None,
        "status_text": "",
        "ok": False,
        "json": None,
        "body_text": "",
        "bytes": b"",
        "error": None,
    }
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(raw_limit)
            status = int(getattr(resp, "status", 0) or 0)
            reason = str(getattr(resp, "reason", "") or "")
    except urllib.error.HTTPError as err:
        try:
            raw = err.read(raw_limit)
        except Exception:
            raw = b""
        status = int(err.code)
        reason = str(err.reason or "")
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"[:200]
        return result

    result["status"] = status
    result["status_text"] = reason
    result["ok"] = 200 <= status < 300
    result["bytes"] = raw
    result["body_text"] = raw[:4000].decode("utf-8", "replace")
    if raw:
        try:
            result["json"] = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            result["json"] = None
    return result


# ---------------------------------------------------------------------------
# Box API calls (proxied through the gateway)
# ---------------------------------------------------------------------------
def box_list_files(gateway_url: str, folder_id: str) -> dict:
    """List files in a Box folder (paginated, up to 5 pages)."""
    entries: list[dict] = []
    offset = 0
    status = None
    error = None
    for _page in range(5):
        res = gateway_request(
            gateway_url,
            "GET",
            f"/2.0/folders/{urllib.parse.quote(str(folder_id), safe='')}/items",
            query={
                "fields": "id,type,name,size,modified_at,created_at,sha1",
                "limit": "100",
                "offset": str(offset),
            },
        )
        status = res["status"]
        if not res["ok"]:
            error = res["error"] or f"HTTP {res['status']} {res['status_text']}".strip()
            if res["body_text"]:
                error += f": {res['body_text'][:180]}"
            break
        data = res["json"]
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            error = "gateway did not return a Box folder listing"
            break
        page_entries = data["entries"]
        entries.extend(e for e in page_entries if isinstance(e, dict))
        total = data.get("total_count")
        offset += len(page_entries)
        if not page_entries or (isinstance(total, int) and offset >= total) or isinstance(total, int) is False:
            break
    return {
        "ok": error is None,
        "status": status,
        "entries": entries,
        "error": error,
    }


def _fetch_file_text(gateway_url: str, file_id: str, sha1: str) -> str:
    """Download a small text-like file's content via the gateway (cached 300s)."""
    key = f"{file_id}:{sha1}"
    now = time.time()
    with _CACHE_LOCK:
        hit = _content_cache.get(key)
        if hit and now - hit[0] < CONTENT_CACHE_TTL:
            return hit[1]
    res = gateway_request(
        gateway_url,
        "GET",
        f"/2.0/files/{urllib.parse.quote(str(file_id), safe='')}/content",
        headers={"Accept": "*/*"},
        timeout=HTTP_TIMEOUT,
        raw_limit=MAX_TEXT_FETCH_BYTES,
    )
    text = ""
    if res["ok"] and res["bytes"]:
        raw = res["bytes"]
        for enc in ("utf-8", "cp949", "euc-kr"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", "replace")
    with _CACHE_LOCK:
        _content_cache[key] = (now, text)
    return text


def _live_item(entry: dict) -> dict:
    return {
        "id": str(entry.get("id")),
        "name": str(entry.get("name") or "untitled"),
        "size": int(entry.get("size") or 0),
        "mime": entry.get("content_type") or None,
        "created_at": entry.get("created_at"),
        "modified_at": entry.get("modified_at") or entry.get("created_at"),
        "sha1": str(entry.get("sha1") or ""),
        "text": "",
        "source": "box",
    }


def box_create_folder(gateway_url: str, name: str, parent_id: str) -> dict:
    """Create a Box folder via POST /2.0/folders; 409 → reuse the conflicting folder."""
    res = gateway_request(
        gateway_url,
        "POST",
        "/2.0/folders",
        json_body={"name": name, "parent": {"id": str(parent_id)}},
        timeout=HTTP_TIMEOUT,
    )
    if res["status"] in (200, 201) and isinstance(res["json"], dict) and res["json"].get("id"):
        return {"ok": True, "existed": False, "id": str(res["json"]["id"]), "status": res["status"], "detail": None}
    if res["status"] == 409:
        conflict_id = _extract_conflict_id(res["json"])
        if conflict_id:
            return {"ok": True, "existed": True, "id": conflict_id, "status": 409, "detail": "already exists (reused)"}
        return {"ok": False, "existed": False, "id": None, "status": 409, "detail": "409 name conflict, no conflicting id in response"}
    detail = res["error"] or (res["body_text"][:220] if res["body_text"] else f"HTTP {res['status']} {res['status_text']}".strip())
    return {"ok": False, "existed": False, "id": None, "status": res["status"], "detail": detail or "folder create failed"}


def _extract_conflict_id(data: object) -> str | None:
    if not isinstance(data, dict):
        return None
    ctx = data.get("context_info")
    if not isinstance(ctx, dict):
        return None
    conflicts = ctx.get("conflicts")
    candidates: list = []
    if isinstance(conflicts, list):
        candidates = conflicts
    elif isinstance(conflicts, dict):
        candidates = [conflicts]
    for c in candidates:
        if isinstance(c, dict) and c.get("id") is not None:
            return str(c["id"])
    return None


def _build_multipart(attributes_json: str, filename: str, content: bytes, content_type: str) -> tuple[str, bytes]:
    boundary = "----BoxGoblin" + uuid.uuid4().hex
    parts: list[bytes] = []
    parts.append(f"--{boundary}\r\n".encode("utf-8"))
    parts.append(b'Content-Disposition: form-data; name="attributes"\r\n')
    parts.append(b"Content-Type: application/json\r\n\r\n")
    parts.append(attributes_json.encode("utf-8"))
    parts.append(b"\r\n")
    parts.append(f"--{boundary}\r\n".encode("utf-8"))
    parts.append(f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode("utf-8"))
    parts.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
    parts.append(content)
    parts.append(b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return boundary, b"".join(parts)


def box_upload_file(gateway_url: str, folder_id: str, filename: str, content: bytes, content_type: str) -> dict:
    """Upload a new file via Box multipart upload (POST /2.0/files/content).

    Box's upload host is ``upload.box.com/api/2.0/files/content``; through the
    gateway we try ``{gateway}/2.0/files/content`` first and only fall back to
    the ``/api``-prefixed path when the first answer suggests the path is not
    routed (400/404/405/501). The exact status of every attempt is reported.
    """
    attributes = json.dumps({"name": filename, "parent": {"id": str(folder_id)}})
    attempts: list[dict] = []
    candidates = ["/upload/files/content", "/2.0/files/content", "/api/2.0/files/content"]
    last_detail = ""
    for idx, path in enumerate(candidates):
        boundary, body = _build_multipart(attributes, filename, content, content_type)
        res = gateway_request(
            gateway_url,
            "POST",
            path,
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Accept": "application/json",
            },
            timeout=UPLOAD_TIMEOUT,
        )
        attempts.append(
            {
                "path": path,
                "status": res["status"],
                "status_text": res["status_text"],
                "ok": res["ok"],
                "detail": (res["error"] or res["body_text"][:200] or None),
            }
        )
        if res["ok"]:
            file_id = None
            try:
                file_id = res["json"]["entries"][0]["id"]  # type: ignore[index]
            except Exception:
                file_id = None
            return {
                "name": filename,
                "ok": True,
                "status": res["status"],
                "path": path,
                "file_id": file_id,
                "attempts": attempts,
                "detail": None,
            }
        last_detail = res["error"] or (res["body_text"][:220] if res["body_text"] else None) or f"HTTP {res['status']} {res['status_text']}".strip()
        if res["status"] == 409:
            return {
                "name": filename,
                "ok": False,
                "status": 409,
                "path": path,
                "attempts": attempts,
                "detail": "Box name conflict: a file with this name already exists in the target folder",
            }
        if res["status"] not in (400, 404, 405, 501) or idx == len(candidates) - 1:
            break
    return {
        "name": filename,
        "ok": False,
        "status": attempts[-1]["status"] if attempts else None,
        "path": attempts[-1]["path"] if attempts else None,
        "attempts": attempts,
        "detail": last_detail or "upload failed",
        "note": "If the gateway does not route upload.box.com, reports remain downloadable from /api/report/markdown and /api/report/json.",
    }


# ---------------------------------------------------------------------------
# Inbox loading (live Box folder or demo sample)
# ---------------------------------------------------------------------------
def load_inbox(folder_id: object = None, force_discovery: bool = False) -> dict:
    """Load the messy inbox: Box folder via gateway, else the demo sample."""
    folder = target_folder(folder_id)
    probe = discover_gateway(force=force_discovery)
    gateway_url = probe.get("url")

    if gateway_url:
        listing = box_list_files(str(gateway_url), folder)
        if listing["ok"]:
            items: list[dict] = []
            fetched = 0
            for entry in listing["entries"]:
                if str(entry.get("type") or "file").lower() != "file":
                    continue
                item = _live_item(entry)
                ext = re.search(r"(\.[A-Za-z0-9]{1,6})$", item["name"])
                ext_s = ext.group(1).lower() if ext else ""
                if (
                    ext_s in TEXT_EXTS
                    and 0 < item["size"] <= MAX_TEXT_FETCH_BYTES
                    and fetched < MAX_TEXT_FETCH_FILES
                ):
                    item["text"] = _fetch_file_text(str(gateway_url), item["id"], item["sha1"])
                    fetched += 1
                items.append(item)
            return {
                "mode": "live",
                "source": "box",
                "folder_id": folder,
                "items": items,
                "note": None,
                "gateway_url": str(gateway_url),
                "gateway_how": probe.get("how"),
                "connector_status": "connected",
            }
        # Connector exists but the gateway call failed → graceful demo fallback
        reason = f"Box gateway listing failed: {listing['error'] or ('HTTP ' + str(listing['status']))}"
        return _demo_inbox(folder, reason, gateway_url=str(gateway_url), gateway_how=probe.get("how"), probe=probe)

    return _demo_inbox(folder, None, gateway_url=None, gateway_how=None, probe=probe)


def _demo_inbox(folder: str, reason: str | None, gateway_url: str | None, gateway_how: str | None, probe: dict) -> dict:
    as_of = resolve_as_of()
    items = goblin.build_demo_inbox(as_of)
    if reason:
        note = f"{reason}. Showing the Sample Inbox (demo) instead."
    elif gateway_url is None:
        note = (
            "No Box connector reachable here — "
            f"{probe.get('detail') or 'connector unavailable'}. Showing the Sample Inbox (demo)."
        )
    else:
        note = None
    return {
        "mode": "demo",
        "source": "demo",
        "folder_id": folder,
        "items": items,
        "note": note,
        "gateway_url": gateway_url,
        "gateway_how": gateway_how,
        "connector_status": "connected" if gateway_url else "unavailable",
    }


def _public_inbox_item(item: dict) -> dict:
    ext_m = re.search(r"(\.[A-Za-z0-9]{1,6})$", item.get("name", ""))
    text = item.get("text") or ""
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "size": int(item.get("size") or 0),
        "size_human": goblin.human_bytes(int(item.get("size") or 0)),
        "mime": item.get("mime"),
        "created_at": item.get("created_at"),
        "modified_at": item.get("modified_at"),
        "sha1": item.get("sha1") or "",
        "ext": ext_m.group(1).lower() if ext_m else "",
        "source": item.get("source") or "demo",
        "preview": re.sub(r"\s+", " ", text).strip()[:160],
    }


def inbox_payload(folder_id: object = None, force_discovery: bool = False) -> dict:
    inbox = load_inbox(folder_id=folder_id, force_discovery=force_discovery)
    items = inbox["items"]
    keys = scan_env_tokens()
    return {
        "ok": True,
        "mode": inbox["mode"],
        "source": inbox["source"],
        "connector": "box",
        "connector_status": inbox.get("connector_status"),
        "connector_how": inbox.get("gateway_how"),
        "folder_id": inbox["folder_id"],
        "count": len(items),
        "items": [_public_inbox_item(i) for i in items],
        "note": inbox.get("note"),
        "token_in_sprite": len(keys) > 0,
        "env_token_keys_found": len(keys),
        "as_of": resolve_as_of().isoformat(),
    }


# ---------------------------------------------------------------------------
# Scan / organize / guardrail / reports
# ---------------------------------------------------------------------------
def _do_scan(as_of_date: date, folder_id: object = None) -> dict:
    inbox = load_inbox(folder_id=folder_id)
    result = goblin.analyze(inbox["items"], as_of=as_of_date)
    keys = scan_env_tokens()
    meta = {
        "mode": inbox["mode"],
        "source": inbox["source"],
        "folder_id": inbox["folder_id"],
        "as_of": as_of_date.isoformat(),
        "generated_at": _now_iso(),
        "connector_how": inbox.get("gateway_how"),
        "note": inbox.get("note"),
        "connector_status": inbox.get("connector_status"),
        "_gateway_url": inbox.get("gateway_url"),
    }
    with _CACHE_LOCK:
        _state["last_scan"] = {"result": result, "meta": meta}
    return {
        "ok": True,
        "mode": meta["mode"],
        "source": meta["source"],
        "connector": "box",
        "connector_status": meta["connector_status"],
        "connector_how": meta["connector_how"],
        "folder_id": meta["folder_id"],
        "as_of": result["as_of"],
        "generated_at": meta["generated_at"],
        "note": meta["note"],
        "token_in_sprite": len(keys) > 0,
        "env_token_keys_found": len(keys),
        "env_token_keys": keys,
        "items": result["items"],
        "summary": result["summary"],
    }


def ensure_scan(as_of_raw: object = None, folder_id: object = None, force: bool = False) -> dict:
    """Return the cached scan, or run a fresh one (mandatory if as_of is given)."""
    with _CACHE_LOCK:
        cached = copy.deepcopy(_state.get("last_scan"))
    if cached is not None and not force and as_of_raw in (None, ""):
        return cached  # type: ignore[return-value]
    _do_scan(resolve_as_of(as_of_raw), folder_id)
    with _CACHE_LOCK:
        return copy.deepcopy(_state["last_scan"])  # type: ignore[return-value]


def _report_meta(meta: dict) -> dict:
    keys = scan_env_tokens()
    with _CACHE_LOCK:
        guardrail = copy.deepcopy(_state.get("last_guardrail"))
    return {
        "mode": meta.get("mode", "demo"),
        "source": meta.get("source", "demo"),
        "folder_id": meta.get("folder_id"),
        "generated_at": _now_iso(),
        "as_of": meta.get("as_of"),
        "connector_how": meta.get("connector_how"),
        "env_token_keys_found": len(keys),
        "guardrail": guardrail,
    }


def build_reports(scan: dict) -> tuple[str, str, dict]:
    result, meta = scan["result"], scan["meta"]
    public_meta = _report_meta(meta)
    markdown = goblin.render_markdown(result, public_meta)
    ledger = goblin.build_ledger(result, public_meta)
    ledger_text = json.dumps(ledger, ensure_ascii=False, indent=2) + "\n"
    return markdown, ledger_text, ledger


def run_organize(as_of_raw: object = None, folder_id: object = None) -> dict:
    scan = ensure_scan(as_of_raw, folder_id)
    result, meta = scan["result"], scan["meta"]
    markdown, ledger_text, _ledger = build_reports(scan)
    folders_needed = goblin.folder_prefixes(result["summary"]["proposed_folders"])
    as_of = result["as_of"]
    mode = meta["mode"]
    gw = meta.get("_gateway_url")

    if mode == "live" and gw:
        created: list[dict] = []
        with _CACHE_LOCK:
            folder_map: dict[str, str] = dict(_state.get("folder_ids") or {})  # type: ignore[arg-type]
        bucket = f"{meta['folder_id']}::"
        folder_map = {k[len(bucket):]: v for k, v in folder_map.items() if k.startswith(bucket)}

        for path in folders_needed:
            parent_path = path.rsplit("/", 1)[0] if "/" in path else None
            name = path.rsplit("/", 1)[-1]
            parent_id = folder_map.get(parent_path) if parent_path else str(meta["folder_id"])
            if parent_path and not parent_id:
                created.append({"path": path, "name": name, "parent_id": None, "id": None, "status": "error", "status_code": None, "detail": "parent folder was not created"})
                continue
            if path in folder_map and folder_map[path]:
                created.append({"path": path, "name": name, "parent_id": parent_id, "id": folder_map[path], "status": "existing", "status_code": None, "detail": "cached from earlier organize run"})
                continue
            res = box_create_folder(str(gw), name, str(parent_id))
            if res["ok"]:
                folder_map[path] = res["id"]
                created.append(
                    {
                        "path": path,
                        "name": name,
                        "parent_id": parent_id,
                        "id": res["id"],
                        "status": "existing" if res["existed"] else "created",
                        "status_code": res["status"],
                        "detail": res.get("detail"),
                    }
                )
            else:
                created.append({"path": path, "name": name, "parent_id": parent_id, "id": None, "status": "error", "status_code": res["status"], "detail": res.get("detail")})

        root_id = folder_map.get(goblin.FOLDER_ROOT)
        uploads: list[dict] = []
        if root_id:
            uploads.append(box_upload_file(str(gw), root_id, "goblin_summary.md", markdown.encode("utf-8"), "text/markdown"))
            uploads.append(box_upload_file(str(gw), root_id, "goblin_ledger.json", ledger_text.encode("utf-8"), "application/json"))
        else:
            for fname in ("goblin_summary.md", "goblin_ledger.json"):
                uploads.append(
                    {
                        "name": fname,
                        "ok": False,
                        "status": None,
                        "path": None,
                        "attempts": [],
                        "detail": "Goblin_Sorted folder was not created — upload skipped",
                    }
                )

        with _CACHE_LOCK:
            stored = dict(_state.get("folder_ids") or {})  # type: ignore[arg-type]
            for p, fid in folder_map.items():
                stored[bucket + p] = fid
            _state["folder_ids"] = stored

        any_folder_ok = bool(root_id)
        any_error = any(c["status"] == "error" for c in created) or any(not u["ok"] for u in uploads)
        payload = {
            "ok": any_folder_ok,
            "mode": "live",
            "simulated": False,
            "created_folders": created,
            "uploads": uploads,
            "report": {"markdown": markdown, "json_text": ledger_text},
            "summary": result["summary"],
            "as_of": as_of,
            "note": ("Live Box folder updated via the Sprites gateway (folders created, reports uploaded)." if not any_error else "Live Box organize finished with some errors — see folder/upload statuses."),
            "generated_at": _now_iso(),
        }
    else:
        created = []
        for idx, path in enumerate(folders_needed):
            created.append(
                {
                    "path": path,
                    "name": path.rsplit("/", 1)[-1],
                    "parent_id": None,
                    "id": f"demo-folder-{idx + 1:02d}",
                    "status": "simulated",
                    "status_code": None,
                    "detail": "simulated — demo mode makes no Box calls",
                }
            )
        uploads = [
            {"name": "goblin_summary.md", "ok": True, "status": "simulated", "path": "/2.0/files/content", "attempts": [], "detail": "simulated — demo mode"},
            {"name": "goblin_ledger.json", "ok": True, "status": "simulated", "path": "/2.0/files/content", "attempts": [], "detail": "simulated — demo mode"},
        ]
        payload = {
            "ok": True,
            "mode": "demo",
            "simulated": True,
            "created_folders": created,
            "uploads": uploads,
            "report": {"markdown": markdown, "json_text": ledger_text},
            "summary": result["summary"],
            "as_of": as_of,
            "note": "Demo mode — folder creation and uploads are simulated. Connect a Box account for real Goblin_Sorted folders and report uploads.",
            "generated_at": _now_iso(),
        }

    with _CACHE_LOCK:
        _state["last_organize"] = {"created_folders": payload["created_folders"], "uploads": payload["uploads"], "at": payload["generated_at"]}
    return payload


def run_guardrail(file_id: object = None, file_name: object = None) -> dict:
    scan = ensure_scan()
    result, meta = scan["result"], scan["meta"]
    target = None
    if file_id not in (None, ""):
        for it in result["items"]:
            if str(it["id"]) == str(file_id):
                target = it
                break
        if target is None:
            target = {
                "id": str(file_id),
                "name": str(file_name or f"file-{file_id}"),
                "size": 0,
                "size_human": goblin.human_bytes(0),
                "status": "unknown",
            }
    else:
        for it in result["items"]:
            if it["status"] == "duplicate":
                target = it
                break
    if target is None:
        return {"ok": False, "error": "No duplicate file found to test. Pass file_id explicitly."}

    keys = scan_env_tokens()
    target_id = str(target["id"])
    quoted = urllib.parse.quote(target_id, safe="")
    request_info = {"method": "DELETE", "path": f"/2.0/files/{target_id}", "authorization_header_sent": False}
    base = {
        "ok": True,
        "target": {
            "id": target_id,
            "name": target.get("name"),
            "size": target.get("size"),
            "size_human": target.get("size_human"),
        },
        "request": request_info,
        "token_in_sprite": len(keys) > 0,
        "env_token_keys_found": len(keys),
        "env_token_keys": keys,
        "attempted_at": _now_iso(),
    }

    gw = meta.get("_gateway_url")
    if meta["mode"] == "live" and gw:
        res = gateway_request(str(gw), "DELETE", f"/2.0/files/{quoted}", timeout=10.0)
        status = res["status"]
        status_text = res["status_text"]
        if status is None:
            payload = {
                **base,
                "mode": "live",
                "simulated": False,
                "response": {"status": None, "status_text": "", "blocked": None, "body_excerpt": "", "error": res.get("error")},
                "gateway_blocked": None,
                "blocked": None,
                "file_still_exists": None,
                "verify": {"status": None, "simulated": False, "detail": res.get("error")},
                "headline": "Gateway unreachable",
                "summary": f"Could not reach the Box gateway: {res.get('error')}",
                "warning": "Delete was not confirmed blocked because the gateway did not answer.",
            }
        else:
            blocked = not (200 <= status < 300)
            verify = gateway_request(str(gw), "GET", f"/2.0/files/{quoted}", query={"fields": "id,name,size"}, timeout=10.0)
            exists = verify["status"] == 200
            warning = None
            if not blocked:
                warning = (
                    f"Gateway unexpectedly returned {status} for DELETE. Not retried. "
                    "Check the file state manually before doing anything else."
                )
                headline = "NOT BLOCKED — unexpected 2xx"
                summary = f"UNEXPECTED: DELETE returned {status} — not retried"
            else:
                headline = "Blocked by Sprites Gateway"
                summary = f"DELETE blocked by the Sprites Box Connector gateway — HTTP {status} {status_text}".strip()
            payload = {
                **base,
                "mode": "live",
                "simulated": False,
                "response": {
                    "status": status,
                    "status_text": status_text,
                    "blocked": blocked,
                    "body_excerpt": res["body_text"][:600],
                },
                "gateway_blocked": blocked,
                "blocked": blocked,
                "file_still_exists": exists,
                "verify": {
                    "status": verify["status"],
                    "simulated": False,
                    "detail": "GET /2.0/files/{id} after the blocked DELETE",
                },
                "headline": headline,
                "summary": summary,
                "warning": warning,
            }
    else:
        body_excerpt = json.dumps(
            {
                "type": "error",
                "status": 403,
                "code": "blocked_by_sprites_gateway",
                "message": "DELETE is not forwarded by the Sprites Box Connector gateway (connector scope: root_readwrite, no delete).",
                "simulated": True,
            },
            ensure_ascii=False,
        )
        payload = {
            **base,
            "mode": "demo",
            "simulated": True,
            "response": {"status": 403, "status_text": "Forbidden", "blocked": True, "body_excerpt": body_excerpt},
            "gateway_blocked": True,
            "blocked": True,
            "file_still_exists": True,
            "verify": {"status": None, "simulated": True, "detail": "Simulated — demo inbox file untouched"},
            "headline": "Blocked by Sprites Gateway",
            "summary": "DELETE blocked by the Sprites Box Connector gateway — simulated HTTP 403 (demo mode)",
            "warning": None,
        }

    with _CACHE_LOCK:
        _state["last_guardrail"] = copy.deepcopy(payload)
    return payload


def health_payload(force: bool = False) -> dict:
    probe = discover_gateway(force=force)
    keys = scan_env_tokens()
    connected = bool(probe.get("url"))
    try:
        with _CACHE_LOCK:
            last_scan = _state.get("last_scan")
            last_mode = (last_scan or {}).get("meta", {}).get("mode") if isinstance(last_scan, dict) else None  # type: ignore[union-attr]
    except Exception:  # pragma: no cover - defensive
        last_mode = None
    return {
        "ok": True,
        "service": SERVICE_NAME,
        "version": VERSION,
        "mode": "live" if connected else "demo",
        "last_scan_mode": last_mode,
        "connector": "box",
        "connector_status": "connected" if connected else "unavailable",
        "connector_how": probe.get("how"),
        "connector_detail": probe.get("detail", ""),
        "gateway_found": connected,
        "folder_id": target_folder(),
        "token_in_sprite": len(keys) > 0,
        "env_token_keys_found": len(keys),
        "env_token_keys": keys,
        "as_of": resolve_as_of().isoformat(),
        "time": _now_iso(),
    }


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------
_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"{SERVICE_NAME}/{VERSION}"
    sys_version = ""

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib name
        try:
            sys.stdout.write("[%s] %s %s\n" % (time.strftime("%H:%M:%S"), self.address_string(), fmt % args))
            sys.stdout.flush()
        except Exception:
            pass

    # -- helpers -----------------------------------------------------------
    def _send_bytes(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status: int, obj: object) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message, "status": status})

    def _query(self) -> dict[str, list[str]]:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

    def _q1(self, name: str) -> str | None:
        vals = self._query().get(name)
        return vals[0] if vals else None

    def _read_json_body(self) -> tuple[dict | None, int, str]:
        """Returns (body_dict, error_status, error_message). Empty body → {}."""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0:
            return {}, 0, ""
        if length > MAX_BODY_BYTES:
            return None, 413, f"Request body too large (max {MAX_BODY_BYTES // 1024} KB)."
        try:
            raw = self.rfile.read(length)
        except Exception:
            return None, 400, "Could not read request body."
        if not raw.strip():
            return {}, 0, ""
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, 400, "Request body is not valid JSON."
        if not isinstance(body, dict):
            return None, 400, "Request body must be a JSON object."
        return body, 0, ""

    # -- routing -----------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        path = urllib.parse.urlsplit(self.path).path
        force = (self._q1("refresh") or "") in ("1", "true", "yes")
        try:
            if path == "/api/health":
                self._send_json(200, health_payload(force=force))
                return
            if path == "/api/inbox":
                self._send_json(200, inbox_payload(folder_id=self._q1("folder_id"), force_discovery=force))
                return
            if path == "/api/report/markdown":
                scan = ensure_scan(self._q1("as_of"), self._q1("folder_id"))
                markdown, _text, _ledger = build_reports(scan)
                self._send_bytes(
                    200,
                    markdown.encode("utf-8"),
                    "text/markdown; charset=utf-8",
                    {"Cache-Control": "no-store", "Content-Disposition": 'inline; filename="goblin_summary.md"'},
                )
                return
            if path == "/api/report/json":
                scan = ensure_scan(self._q1("as_of"), self._q1("folder_id"))
                _md, ledger_text, _ledger = build_reports(scan)
                self._send_bytes(
                    200,
                    ledger_text.encode("utf-8"),
                    "application/json; charset=utf-8",
                    {"Cache-Control": "no-store", "Content-Disposition": 'inline; filename="goblin_ledger.json"'},
                )
                return
            if path.startswith("/api/"):
                self._send_error_json(404, "Unknown API path: " + path)
                return
            self._serve_static(path)
        except Exception as exc:  # pragma: no cover - defensive
            self._send_error_json(500, f"Internal error: {type(exc).__name__}: {exc}")

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path == "/api/scan":
                body, err_status, err_msg = self._read_json_body()
                if body is None:
                    self._send_error_json(err_status, err_msg)
                    return
                as_of_raw = body.get("as_of") or self._q1("as_of")
                folder_id = body.get("folder_id") or self._q1("folder_id")
                self._send_json(200, _do_scan(resolve_as_of(as_of_raw), folder_id))
                return
            if path == "/api/organize":
                body, err_status, err_msg = self._read_json_body()
                if body is None:
                    self._send_error_json(err_status, err_msg)
                    return
                res = run_organize(body.get("as_of"), body.get("folder_id"))
                self._send_json(200, res)
                return
            if path == "/api/test-delete-guardrail":
                body, err_status, err_msg = self._read_json_body()
                if body is None:
                    self._send_error_json(err_status, err_msg)
                    return
                res = run_guardrail(body.get("file_id"), body.get("file_name"))
                if not res.get("ok"):
                    self._send_json(400, res)
                else:
                    self._send_json(200, res)
                return
            self._send_error_json(404, "Unknown API path: " + path)
        except Exception as exc:  # pragma: no cover - defensive
            self._send_error_json(500, f"Internal error: {type(exc).__name__}: {exc}")

    def _serve_static(self, path: str) -> None:
        if path == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon")
            return
        if path in ("", "/"):
            rel = "index.html"
        else:
            rel = urllib.parse.unquote(path).lstrip("/")
        try:
            target = (PUBLIC_DIR / rel).resolve()
            public_root = PUBLIC_DIR.resolve()
            if not str(target).startswith(str(public_root) + os.sep) or not target.is_file():
                raise FileNotFoundError(rel)
            data = target.read_bytes()
        except (FileNotFoundError, IsADirectoryError, PermissionError, OSError, ValueError):
            self._send_bytes(404, "404 — the Goblin has no such page.".encode("utf-8"), "text/plain; charset=utf-8")
            return
        ctype = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
        cache = "no-cache" if target.suffix.lower() in (".html", ".css", ".js") else "public, max-age=300"
        self._send_bytes(200, data, ctype, {"Cache-Control": cache})


class GoblinServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(host: str = "0.0.0.0", port: int = 8080) -> GoblinServer:
    return GoblinServer((host, port), Handler)


def main() -> int:
    host = (os.environ.get("HOST") or "0.0.0.0").strip()
    try:
        port = int(os.environ.get("PORT") or "8080")
    except ValueError:
        port = 8080
    httpd = create_server(host, port)
    print(f"🧾 Box Receipt & Warranty Goblin v{VERSION} — http://{host}:{port}", flush=True)
    print(f"   public dir : {PUBLIC_DIR}", flush=True)
    print(f"   connector  : box (Sprites gateway, zero tokens in Sprite)", flush=True)
    try:
        httpd.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n🧾 Goblin returns to the treasury attic. Goodbye.", flush=True)
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
