"""Tests for server.py — connector discovery, live gateway path, demo fallback, HTTP API.

Run from the project root:  python3 -m unittest -v
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import goblin  # noqa: E402
import server  # noqa: E402

AS_OF = "2026-12-28"


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_json(base: str, path: str, payload: object | None = None, raw: bytes | None = None, timeout: float = 10.0):
    url = base + path
    if payload is None and raw is None:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
    else:
        data = raw if raw is not None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST")
    try:
        with _opener().open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, json.loads(body) if body else None
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", "replace")
        try:
            return err.code, json.loads(body)
        except ValueError:
            return err.code, {"raw": body}


def http_raw(base: str, path: str, timeout: float = 10.0):
    req = urllib.request.Request(base + path)
    try:
        with _opener().open(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers)


class EnvPatch:
    """Temporarily set / remove environment variables."""

    def __init__(self, **values):
        self.values = values
        self._old: dict[str, str | None] = {}

    def __enter__(self):
        for k, v in self.values.items():
            self._old[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *exc):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class AppServer:
    def __init__(self):
        self.httpd = server.create_server("127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=3)


# ---------------------------------------------------------------------------
# Fake Sprites Box Connector gateway
# ---------------------------------------------------------------------------
class FakeGatewayState:
    def __init__(self, files=None, upload_mode="ok", delete_status=403):
        self.files: dict[str, dict] = {}
        for f in files or []:
            self.files[f["id"]] = f
        self.folders = {"12345": {"id": "12345", "name": "Hackmas_Messy_Inbox", "parent": None}}
        self.requests: list[dict] = []
        self.uploads: list[dict] = []
        self.deletes: list[dict] = []
        self.upload_mode = upload_mode
        self.delete_status = delete_status
        self.next_folder_id = 900

    def headers_all_clean(self) -> bool:
        return all("authorization" not in r["headers"] for r in self.requests)


class FakeGateway:
    def __init__(self, state: FakeGatewayState):
        self.state = state
        st = state

        class _H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # silence
                pass

            def _json(self, status, obj):
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _record(self, method):
                st.requests.append(
                    {
                        "method": method,
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                    }
                )

            def do_GET(self):  # noqa: N802
                self._record("GET")
                path = urllib.parse.urlsplit(self.path).path
                m = re.match(r"^/gw/2\.0/folders/([^/]+)/items$", path)
                if m:
                    fid = m.group(1)
                    if fid not in st.folders:
                        return self._json(404, {"type": "error", "status": 404, "message": "Not Found"})
                    entries = [
                        {
                            "type": "file",
                            "id": f["id"],
                            "name": f["name"],
                            "size": f["size"],
                            "modified_at": f.get("modified_at"),
                            "created_at": f.get("created_at"),
                            "sha1": f.get("sha1"),
                        }
                        for f in st.files.values()
                    ]
                    entries.append({"type": "folder", "id": "555", "name": "Subfolder_Ignored"})
                    return self._json(200, {"total_count": len(entries), "entries": entries, "offset": 0, "limit": 100})
                m = re.match(r"^/gw/2\.0/files/([^/]+)/content$", path)
                if m:
                    f = st.files.get(m.group(1))
                    if not f or f.get("content") is None:
                        return self._json(404, {"type": "error", "status": 404, "message": "Not Found"})
                    raw = f["content"]
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                m = re.match(r"^/gw/2\.0/files/([^/]+)$", path)
                if m:
                    f = st.files.get(m.group(1))
                    if not f:
                        return self._json(404, {"type": "error", "status": 404, "message": "Not Found"})
                    return self._json(200, {"type": "file", "id": f["id"], "name": f["name"], "size": f["size"]})
                return self._json(404, {"type": "error", "status": 404, "message": "Not Found"})

            def do_POST(self):  # noqa: N802
                self._record("POST")
                path = urllib.parse.urlsplit(self.path).path
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                if path == "/gw/2.0/folders":
                    data = json.loads(body.decode("utf-8"))
                    name = data["name"]
                    parent = str(data["parent"]["id"])
                    for f in st.folders.values():
                        if f["name"] == name and str(f["parent"]) == parent:
                            return self._json(
                                409,
                                {
                                    "type": "error",
                                    "status": 409,
                                    "code": "item_name_in_use",
                                    "context_info": {
                                        "conflicts": {"type": "folder", "id": f["id"], "name": f["name"], "parent": {"id": parent}}
                                    },
                                },
                            )
                    st.next_folder_id += 1
                    fid = str(st.next_folder_id)
                    st.folders[fid] = {"id": fid, "name": name, "parent": parent}
                    return self._json(201, {"type": "folder", "id": fid, "name": name, "parent": {"id": parent}})
                if path in ("/gw/2.0/files/content", "/gw/api/2.0/files/content"):
                    if st.upload_mode == "not_found":
                        return self._json(404, {"type": "error", "status": 404, "message": "Not Found"})
                    if st.upload_mode == "forbidden":
                        return self._json(403, {"type": "error", "status": 403, "message": "blocked by gateway"})
                    if st.upload_mode == "conflict":
                        return self._json(409, {"type": "error", "status": 409, "code": "item_name_in_use"})
                    text = body.decode("utf-8", "replace")
                    m = re.search(r'name="attributes"\r\nContent-Type: application/json\r\n\r\n(.*?)\r\n--', text, re.S)
                    attrs = json.loads(m.group(1)) if m else {}
                    st.uploads.append({"name": attrs.get("name"), "parent": attrs.get("parent", {}).get("id"), "body_len": len(body), "path": path})
                    return self._json(201, {"entries": [{"type": "file", "id": f"up-{len(st.uploads)}", "name": attrs.get("name")}]})
                return self._json(404, {"type": "error", "status": 404})

            def do_DELETE(self):  # noqa: N802
                self._record("DELETE")
                path = urllib.parse.urlsplit(self.path).path
                m = re.match(r"^/gw/2\.0/files/([^/]+)$", path)
                fid = m.group(1) if m else None
                st.deletes.append({"id": fid, "path": path, "headers": {k.lower(): v for k, v in self.headers.items()}})
                if st.delete_status == 403:
                    return self._json(
                        403,
                        {
                            "type": "error",
                            "status": 403,
                            "code": "access_denied_insufficient_permissions",
                            "message": "This operation is not allowed through the Sprites Box connector gateway.",
                        },
                    )
                if st.delete_status == 200:
                    st.files.pop(fid, None)
                    return self._json(200, {})
                return self._json(st.delete_status, {"type": "error", "status": st.delete_status})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/gw"
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)


def _gw_file(id_, name, text=None, size=None, mime="text/plain", modified_at=None):
    content = text.encode("utf-8") if text is not None else None
    return {
        "id": id_,
        "name": name,
        "size": len(content) if (size is None and content is not None) else (size or 0),
        "modified_at": modified_at or "2026-12-20T10:00:00Z",
        "created_at": modified_at or "2026-12-20T09:00:00Z",
        "sha1": hashlib.sha1(content).hexdigest() if content is not None else hashlib.sha1(f"bin:{id_}".encode()).hexdigest(),
        "content": content,
    }


def _live_files():
    receipt = "RECEIPT\nMerchant: 테스트상점 (Test Shop)\nDate: 2026-12-20\nTotal: ₩12,000\n"
    return [
        _gw_file("f1", "receipt_coupang_2026-12-20.txt", receipt, modified_at="2026-12-20T10:00:00Z"),
        _gw_file(
            "f2",
            "warranty_tv.md",
            "품질보증서\nMerchant: 삼성전자\n구매일: 2026-01-05\n보증 만료일: 2027-01-05\n",
            modified_at="2026-12-21T10:00:00Z",
        ),
        _gw_file("f3", "receipt_coupang_2026-12-20 (1).txt", receipt, modified_at="2026-12-22T10:00:00Z"),
        _gw_file("f4", "big_video.zip", None, size=60 * 1024 * 1024, modified_at="2026-12-01T10:00:00Z"),
    ]


# ---------------------------------------------------------------------------
# 1) Zero-token env scan
# ---------------------------------------------------------------------------
class EnvTokenScanTests(unittest.TestCase):
    def test_clean_environ_has_no_keys(self):
        self.assertEqual(server.scan_env_tokens({"PATH": "/bin", "PORT": "8080", "BOX_GATEWAY_URL": "http://x"}), [])

    def test_flags_box_and_oauth_credentials(self):
        env = {
            "BOX_TOKEN": "a",
            "BOX_ACCESS_TOKEN": "b",
            "BOX_CLIENT_SECRET": "c",
            "ACCESS_TOKEN": "d",
            "MY_SECRET": "e",
            "API_KEY": "f",
            "SPRITE_PASSWORD": "g",
        }
        found = server.scan_env_tokens(env)
        self.assertEqual(found, sorted(env.keys()))

    def test_unrelated_token_names_are_not_flagged(self):
        env = {"GH_TOKEN": "x", "PICKLE_BRIDGE_TOKEN": "y", "PATH": "/bin"}
        self.assertEqual(server.scan_env_tokens(env), [])


# ---------------------------------------------------------------------------
# 2) Connector discovery parsing
# ---------------------------------------------------------------------------
class ConnectorParsingTests(unittest.TestCase):
    def test_parse_find_connected_uses_connector_gateway(self):
        data = {
            "match": "connected",
            "connector": {"provider": "box", "gateway_base_url": "https://api.sprites.dev/v1/gateway/box/conn_abc/"},
            "candidates": [],
        }
        self.assertEqual(server._parse_find_result(data), "https://api.sprites.dev/v1/gateway/box/conn_abc")

    def test_parse_find_top_level_gateway(self):
        data = {"match": "connected", "gateway_base_url": "http://sprite.internal/v1/gateway/box/conn_1"}
        self.assertEqual(server._parse_find_result(data), "http://sprite.internal/v1/gateway/box/conn_1")

    def test_parse_find_not_connected(self):
        self.assertIsNone(server._parse_find_result({"match": "restricted", "connector": {"provider": "box", "access_reason": "nope"}}))
        self.assertIsNone(server._parse_find_result({"match": "none"}))
        self.assertIsNone(server._parse_find_result("nonsense"))

    def test_parse_find_candidates_only_box_connected(self):
        data = {
            "match": "none",
            "candidates": [
                {"connector": {"provider": "github", "match": "connected", "gateway_base_url": "https://gw/github"}},
                {"connector": {"provider": "box", "match": "connected", "gateway_base_url": "https://gw/box"}},
            ],
        }
        self.assertEqual(server._parse_find_result(data), "https://gw/box")

    def test_parse_list_shapes(self):
        self.assertEqual(server._parse_list_result([{"provider": "box", "gateway_base_url": "https://gw/a/"}]), "https://gw/a")
        self.assertEqual(
            server._parse_list_result({"connections": [{"connector": {"name": "box", "gateway_base_url": "https://gw/b"}}]}),
            "https://gw/b",
        )
        self.assertEqual(
            server._parse_list_result({"connectors": [{"connector": {"provider": "github", "gateway_base_url": "https://gw/g"}}]}),
            None,
        )
        self.assertIsNone(server._parse_list_result("junk"))

    def test_gateway_request_strips_credential_headers(self):
        state = FakeGatewayState(files=[])
        gw = FakeGateway(state).start()
        try:
            res = server.gateway_request(
                gw.base_url,
                "POST",
                "/2.0/files/content",
                data=b"x",
                headers={"Content-Type": "multipart/form-data; boundary=x", "Authorization": "Bearer leak"},
            )
            # The fake gateway answers 201 for a POST to /gw/2.0/files/content;
            # the point is that the Authorization header was stripped before sending.
            self.assertEqual(res["status"], 201)
            self.assertTrue(state.headers_all_clean(), state.requests)
            self.assertTrue(all("Authorization" not in r["headers"] for r in state.requests))
        finally:
            gw.stop()


# ---------------------------------------------------------------------------
# 3) Discovery order with a fake `sprite-env` binary on PATH
# ---------------------------------------------------------------------------
FAKE_SPRITE_ENV = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_SPRITE_LOG"], "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\n")
mode = os.environ.get("FAKE_SPRITE_MODE", "find_ok")
gw = "https://api.sprites.dev/v1/gateway/box/conn_box1"
if args[:3] == ["connectors", "find", "box"]:
    if mode == "json_only":
        if "--json" in args:
            print(json.dumps({"match": "connected", "connector": {"provider": "box", "gateway_base_url": gw + "/"}}))
            sys.exit(0)
        print("this is not json")
        sys.exit(0)
    if "--json" in args:
        sys.stderr.write("too many arguments\n")
        sys.exit(2)
    if mode == "find_ok":
        print(json.dumps({"match": "connected", "connector": {"provider": "box", "gateway_base_url": gw + "/"}}))
        sys.exit(0)
    if mode == "find_restricted":
        print(json.dumps({"match": "restricted", "connector": {"provider": "box", "access_reason": "not connected"}}))
        sys.exit(0)
    if mode == "list_only":
        print(json.dumps({"match": "none"}))
        sys.exit(0)
    if mode == "broken":
        sys.exit(1)
if args[:2] == ["connectors", "list"]:
    if mode in ("find_restricted", "list_only"):
        print(json.dumps({"connections": [{"connector": {"provider": "box", "gateway_base_url": gw}}], "connectors": []}))
        sys.exit(0)
    print(json.dumps({"connections": []}))
    sys.exit(0)
sys.stderr.write("unknown command\n")
sys.exit(1)
'''


class FakeSpriteEnvTests(unittest.TestCase):
    """Discovery through a fake `sprite-env` binary (no BOX_GATEWAY_URL override)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin_dir = Path(self.tmp.name) / "bin"
        self.bin_dir.mkdir()
        self.log_path = Path(self.tmp.name) / "sprite-env.log"
        p = self.bin_dir / "sprite-env"
        p.write_text(FAKE_SPRITE_ENV, encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
        self._env = EnvPatch(
            BOX_GATEWAY_URL=None,
            PATH=str(self.bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            FAKE_SPRITE_LOG=str(self.log_path),
            SPRITES_GATEWAY_LIST_URL="http://127.0.0.1:1/list",
        )
        self._env.__enter__()
        server.reset_caches()

    def tearDown(self):
        self._env.__exit__(None, None, None)
        server.reset_caches()
        self.tmp.cleanup()

    def _log_lines(self):
        if not self.log_path.exists():
            return []
        return [l for l in self.log_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def test_find_flagless_first_and_json_never_called(self):
        with EnvPatch(FAKE_SPRITE_MODE="find_ok"):
            probe = server.discover_gateway(force=True)
        self.assertEqual(probe["url"], "https://api.sprites.dev/v1/gateway/box/conn_box1")
        self.assertEqual(probe["how"], "sprite-env-find")
        lines = self._log_lines()
        self.assertEqual(lines, ["connectors find box"])
        self.assertFalse(any("--json" in l for l in lines), lines)

    def test_json_flag_is_only_a_fallback(self):
        with EnvPatch(FAKE_SPRITE_MODE="json_only"):
            probe = server.discover_gateway(force=True)
        self.assertEqual(probe["url"], "https://api.sprites.dev/v1/gateway/box/conn_box1")
        self.assertEqual(probe["how"], "sprite-env-find")
        lines = self._log_lines()
        self.assertEqual(lines, ["connectors find box", "connectors find box --json"])

    def test_restricted_find_falls_through_to_connections_list(self):
        with EnvPatch(FAKE_SPRITE_MODE="find_restricted"):
            probe = server.discover_gateway(force=True)
        self.assertEqual(probe["url"], "https://api.sprites.dev/v1/gateway/box/conn_box1")
        self.assertEqual(probe["how"], "sprite-env-list")
        lines = self._log_lines()
        self.assertEqual(lines[:2], ["connectors find box", "connectors list"])

    def test_list_only(self):
        with EnvPatch(FAKE_SPRITE_MODE="list_only"):
            probe = server.discover_gateway(force=True)
        self.assertEqual(probe["how"], "sprite-env-list")
        self.assertTrue(probe["url"].endswith("conn_box1"))

    def test_broken_cli_does_not_crash(self):
        with EnvPatch(FAKE_SPRITE_MODE="broken"):
            probe = server.discover_gateway(force=True)
        self.assertIsNone(probe["url"])
        self.assertIsNone(probe["how"])
        self.assertIn("broken" if False else "failed", probe["detail"])

    def test_env_override_skips_cli(self):
        with EnvPatch(BOX_GATEWAY_URL="http://example.invalid/gw/"):
            probe = server.discover_gateway(force=True)
        self.assertEqual(probe["url"], "http://example.invalid/gw")
        self.assertEqual(probe["how"], "env")
        self.assertEqual(self._log_lines(), [])


# ---------------------------------------------------------------------------
# 4) Live mode through the fake Box gateway
# ---------------------------------------------------------------------------
class LiveGatewayTests(unittest.TestCase):
    def _start(self, gw_state: FakeGatewayState):
        gw = FakeGateway(gw_state).start()
        self.addCleanup(gw.stop)
        self._env = EnvPatch(BOX_GATEWAY_URL=gw.base_url, BOX_FOLDER_ID="12345", GOBLIN_AS_OF=AS_OF, PATH="")
        self._env.__enter__()
        self.addCleanup(self._env.__exit__, None, None, None)
        server.reset_caches()
        server.reset_state()
        app = AppServer().start()
        self.addCleanup(app.stop)
        self.addCleanup(server.reset_state)
        self.addCleanup(server.reset_caches)
        return gw, app

    def test_health_live_reports_connected_and_zero_tokens(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        status, health = http_json(app.base, "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["mode"], "live")
        self.assertEqual(health["connector"], "box")
        self.assertEqual(health["connector_status"], "connected")
        self.assertEqual(health["connector_how"], "env")
        self.assertEqual(health["folder_id"], "12345")
        self.assertFalse(health["token_in_sprite"])
        self.assertEqual(health["env_token_keys_found"], 0)

    def test_inbox_lists_files_skips_subfolders_and_fetches_text(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        status, inbox = http_json(app.base, "/api/inbox")
        self.assertEqual(status, 200)
        self.assertEqual(inbox["mode"], "live")
        self.assertEqual(inbox["source"], "box")
        self.assertEqual(inbox["count"], 4)
        names = [i["name"] for i in inbox["items"]]
        self.assertIn("receipt_coupang_2026-12-20.txt", names)
        self.assertNotIn("Subfolder_Ignored", names)
        receipt = next(i for i in inbox["items"] if i["id"] == "f1")
        self.assertIn("테스트상점", receipt["preview"])
        self.assertNotIn("text", receipt)
        # Every gateway request carried NO Authorization header
        self.assertTrue(state.headers_all_clean(), state.requests)
        self.assertTrue(any(r["path"].startswith("/gw/2.0/files/f1/content") for r in state.requests))

    def test_scan_live_classifies_gateway_files(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        status, scan = http_json(app.base, "/api/scan", {})
        self.assertEqual(status, 200)
        self.assertEqual(scan["mode"], "live")
        self.assertEqual(scan["source"], "box")
        s = scan["summary"]
        self.assertEqual(s["total_items"], 4)
        self.assertEqual(s["counts"], {"Receipts": 1, "Warranties": 1, "Manuals": 0, "Duplicates": 1, "Review": 1})
        self.assertEqual(s["spend"], {"KRW": 12000})
        self.assertEqual(s["expiring_soon"], 1)
        self.assertEqual(s["duplicates"], 1)
        self.assertEqual(s["oversized"], 1)
        self.assertEqual(s["bytes_reclaimable"], 60 * 1024 * 1024 + len(receipt_bytes()))
        by_id = {i["id"]: i for i in scan["items"]}
        self.assertEqual(by_id["f1"]["merchant"], "테스트상점 (Test Shop)")
        self.assertEqual(by_id["f2"]["days_left"], 8)
        self.assertEqual(by_id["f2"]["status"], "expiring_soon")
        self.assertEqual(by_id["f3"]["status"], "duplicate")
        self.assertEqual(by_id["f3"]["is_duplicate_of"], "f1")
        self.assertEqual(by_id["f4"]["status"], "oversized")
        self.assertTrue(state.headers_all_clean())

    def test_organize_live_creates_nested_folders_and_uploads_reports(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        status, res = http_json(app.base, "/api/organize", {})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "live")
        self.assertFalse(res["simulated"])

        created = {c["path"]: c for c in res["created_folders"]}
        self.assertEqual(
            list(created.keys()),
            [
                "Goblin_Sorted",
                "Goblin_Sorted/2026",
                "Goblin_Sorted/Review_Duplicates",
                "Goblin_Sorted/2026/Receipts",
                "Goblin_Sorted/2026/Warranties",
            ],
        )
        for c in created.values():
            self.assertEqual(c["status"], "created", c)
            self.assertTrue(c["id"])
        # Parent chain is correct inside the fake gateway
        by_id = {f["id"]: f for f in state.folders.values()}
        root_id = created["Goblin_Sorted"]["id"]
        self.assertEqual(by_id[root_id]["parent"], "12345")
        self.assertEqual(by_id[created["Goblin_Sorted/2026"]["id"]]["parent"], root_id)
        self.assertEqual(by_id[created["Goblin_Sorted/2026/Receipts"]["id"]]["parent"], created["Goblin_Sorted/2026"]["id"])
        self.assertEqual(by_id[created["Goblin_Sorted/2026/Warranties"]["id"]]["parent"], created["Goblin_Sorted/2026"]["id"])
        self.assertEqual(by_id[created["Goblin_Sorted/Review_Duplicates"]["id"]]["parent"], root_id)

        uploads = {u["name"]: u for u in res["uploads"]}
        self.assertEqual(set(uploads.keys()), {"goblin_summary.md", "goblin_ledger.json"})
        for u in uploads.values():
            self.assertTrue(u["ok"], u)
            self.assertEqual(u["status"], 201)
            self.assertEqual(u["attempts"][0]["path"], "/2.0/files/content")
        self.assertEqual(len(state.uploads), 2)
        self.assertEqual({u["parent"] for u in state.uploads}, {root_id})
        self.assertEqual({u["name"] for u in state.uploads}, {"goblin_summary.md", "goblin_ledger.json"})
        self.assertIn("# 🧾 Box Goblin Dossier", res["report"]["markdown"])
        ledger = json.loads(res["report"]["json_text"])
        self.assertEqual(ledger["mode"], "live")
        self.assertEqual(len(ledger["items"]), 4)
        self.assertTrue(state.headers_all_clean(), [r["headers"] for r in state.requests])
        # No DELETE happened during organize
        self.assertEqual(state.deletes, [])

    def test_organize_live_second_run_reuses_folders_via_cache(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        http_json(app.base, "/api/organize", {})
        folder_count = len(state.folders)
        status, res2 = http_json(app.base, "/api/organize", {})
        self.assertEqual(status, 200)
        self.assertEqual(len(state.folders), folder_count)
        self.assertTrue(all(c["status"] == "existing" for c in res2["created_folders"]), res2["created_folders"])
        self.assertEqual(len(state.uploads), 4)

    def test_organize_live_conflict_409_reuses_existing_folder(self):
        state = FakeGatewayState(files=_live_files())
        state.folders["777"] = {"id": "777", "name": "Goblin_Sorted", "parent": "12345"}
        gw, app = self._start(state)
        status, res = http_json(app.base, "/api/organize", {})
        self.assertEqual(status, 200)
        root = res["created_folders"][0]
        self.assertEqual(root["path"], "Goblin_Sorted")
        self.assertEqual(root["id"], "777")
        self.assertEqual(root["status"], "existing")
        self.assertEqual(root["status_code"], 409)
        # children still created under the reused 777
        self.assertEqual(state.folders[res["created_folders"][1]["id"]]["parent"], "777")

    def test_organize_upload_not_routed_reports_exact_statuses(self):
        state = FakeGatewayState(files=_live_files(), upload_mode="not_found")
        gw, app = self._start(state)
        status, res = http_json(app.base, "/api/organize", {})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        for u in res["uploads"]:
            self.assertFalse(u["ok"])
            self.assertEqual(u["status"], 404)
            self.assertEqual([a["path"] for a in u["attempts"]], ["/2.0/files/content", "/api/2.0/files/content"])
            self.assertEqual([a["status"] for a in u["attempts"]], [404, 404])
            self.assertIn("detail", u)
        # Reports are still returned and downloadable
        self.assertIn("Goblin Dossier", res["report"]["markdown"])
        st, body, hdrs = http_raw(app.base, "/api/report/markdown")
        self.assertEqual(st, 200)
        self.assertIn(b"Goblin Dossier", body)

    def test_organize_upload_forbidden_stops_after_first_path(self):
        state = FakeGatewayState(files=_live_files(), upload_mode="forbidden")
        gw, app = self._start(state)
        status, res = http_json(app.base, "/api/organize", {})
        self.assertEqual(status, 200)
        for u in res["uploads"]:
            self.assertFalse(u["ok"])
            self.assertEqual(u["status"], 403)
            self.assertEqual(len(u["attempts"]), 1)
            self.assertEqual(u["attempts"][0]["path"], "/2.0/files/content")

    def test_organize_upload_conflict_409(self):
        state = FakeGatewayState(files=_live_files(), upload_mode="conflict")
        gw, app = self._start(state)
        status, res = http_json(app.base, "/api/organize", {})
        self.assertEqual(status, 200)
        for u in res["uploads"]:
            self.assertFalse(u["ok"])
            self.assertEqual(u["status"], 409)
            self.assertIn("conflict", u["detail"].lower())

    def test_guardrail_live_blocked_by_gateway(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        status, res = http_json(app.base, "/api/test-delete-guardrail", {})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "live")
        self.assertFalse(res["simulated"])
        self.assertEqual(res["target"]["id"], "f3")
        self.assertEqual(res["request"], {"method": "DELETE", "path": "/2.0/files/f3", "authorization_header_sent": False})
        self.assertEqual(res["response"]["status"], 403)
        self.assertTrue(res["response"]["blocked"])
        self.assertTrue(res["gateway_blocked"])
        self.assertTrue(res["blocked"])
        self.assertTrue(res["file_still_exists"])
        self.assertEqual(res["verify"]["status"], 200)
        self.assertFalse(res["token_in_sprite"])
        self.assertIn("Blocked by Sprites Gateway", res["headline"])
        # Exactly one DELETE attempted, no Authorization header, file still in the fake Box
        self.assertEqual(len(state.deletes), 1)
        self.assertEqual(state.deletes[0]["id"], "f3")
        self.assertNotIn("authorization", state.deletes[0]["headers"])
        self.assertIn("f3", state.files)
        self.assertTrue(state.headers_all_clean())

    def test_guardrail_live_unexpected_2xx_is_not_retried(self):
        state = FakeGatewayState(files=_live_files(), delete_status=200)
        gw, app = self._start(state)
        status, res = http_json(app.base, "/api/test-delete-guardrail", {})
        self.assertEqual(status, 200)
        self.assertEqual(res["response"]["status"], 200)
        self.assertFalse(res["gateway_blocked"])
        self.assertFalse(res["blocked"])
        self.assertIsNotNone(res["warning"])
        self.assertIn("Not retried", res["warning"])
        self.assertEqual(len(state.deletes), 1)
        self.assertFalse(res["file_still_exists"])
        self.assertIn("unexpected", res["headline"].lower())

    def test_guardrail_explicit_file_id(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        status, res = http_json(app.base, "/api/test-delete-guardrail", {"file_id": "f1"})
        self.assertEqual(status, 200)
        self.assertEqual(res["target"]["id"], "f1")
        self.assertEqual(res["target"]["name"], "receipt_coupang_2026-12-20.txt")
        self.assertEqual(state.deletes[0]["id"], "f1")

    def test_guardrail_reported_in_report_markdown_and_json(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        http_json(app.base, "/api/scan", {})
        http_json(app.base, "/api/test-delete-guardrail", {})
        st, body, _ = http_raw(app.base, "/api/report/markdown")
        self.assertEqual(st, 200)
        md = body.decode("utf-8")
        self.assertIn("`DELETE /2.0/files/f3`", md)
        self.assertIn("`403 Forbidden` — BLOCKED", md)
        self.assertIn("BLOCKED", md)
        st, body, _ = http_raw(app.base, "/api/report/json")
        ledger = json.loads(body.decode("utf-8"))
        self.assertEqual(ledger["guardrail"]["response"]["status"], 403)
        self.assertTrue(ledger["guardrail"]["file_still_exists"])

    def test_gateway_listing_failure_falls_back_to_demo_with_reason(self):
        state = FakeGatewayState(files=_live_files())
        gw, app = self._start(state)
        # Point BOX_FOLDER_ID at a folder the fake gateway does not know → 404 from gateway
        with EnvPatch(BOX_FOLDER_ID="99999"):
            status, inbox = http_json(app.base, "/api/inbox")
        self.assertEqual(status, 200)
        self.assertEqual(inbox["mode"], "demo")
        self.assertEqual(inbox["source"], "demo")
        self.assertEqual(inbox["count"], 15)
        self.assertIn("404", inbox["note"])
        self.assertIn("Sample Inbox", inbox["note"])


def receipt_bytes() -> bytes:
    return "RECEIPT\nMerchant: 테스트상점 (Test Shop)\nDate: 2026-12-20\nTotal: ₩12,000\n".encode("utf-8")


# ---------------------------------------------------------------------------
# 5) Demo mode HTTP API (no connector reachable)
# ---------------------------------------------------------------------------
class DemoModeHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._env = EnvPatch(
            BOX_GATEWAY_URL=None,
            BOX_FOLDER_ID=None,
            GOBLIN_AS_OF=AS_OF,
            PATH="",
            SPRITES_GATEWAY_LIST_URL=None,
        )
        cls._env.__enter__()
        server.reset_caches()
        server.reset_state()
        cls.app = AppServer().start()

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls._env.__exit__(None, None, None)
        server.reset_caches()
        server.reset_state()

    def setUp(self):
        server.reset_state()
        server.reset_caches()

    # -- health / inbox ------------------------------------------------------
    def test_health_demo(self):
        status, h = http_json(self.app.base, "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(h["ok"])
        self.assertEqual(h["mode"], "demo")
        self.assertEqual(h["connector"], "box")
        self.assertEqual(h["connector_status"], "unavailable")
        self.assertIsNone(h["connector_how"])
        self.assertEqual(h["folder_id"], "0")
        self.assertFalse(h["token_in_sprite"])
        self.assertEqual(h["env_token_keys_found"], 0)
        self.assertEqual(h["env_token_keys"], [])
        self.assertEqual(h["as_of"], AS_OF)

    def test_health_flags_token_if_present(self):
        with EnvPatch(BOX_ACCESS_TOKEN="pretend-leak"):
            status, h = http_json(self.app.base, "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(h["token_in_sprite"])
        self.assertEqual(h["env_token_keys_found"], 1)
        self.assertEqual(h["env_token_keys"], ["BOX_ACCESS_TOKEN"])

    def test_inbox_demo(self):
        status, inbox = http_json(self.app.base, "/api/inbox")
        self.assertEqual(status, 200)
        self.assertEqual(inbox["mode"], "demo")
        self.assertEqual(inbox["source"], "demo")
        self.assertEqual(inbox["count"], 15)
        self.assertEqual(len(inbox["items"]), 15)
        self.assertIn("Sample Inbox", inbox["note"])
        first = inbox["items"][0]
        for key in ("id", "name", "size", "size_human", "sha1", "ext", "preview"):
            self.assertIn(key, first)
        self.assertNotIn("text", first)
        self.assertTrue(any(i["preview"] for i in inbox["items"]))

    # -- scan ----------------------------------------------------------------
    def test_scan_demo_summary(self):
        status, scan = http_json(self.app.base, "/api/scan", {})
        self.assertEqual(status, 200)
        self.assertTrue(scan["ok"])
        self.assertEqual(scan["mode"], "demo")
        self.assertEqual(scan["source"], "demo")
        self.assertEqual(scan["as_of"], AS_OF)
        self.assertFalse(scan["token_in_sprite"])
        self.assertEqual(scan["env_token_keys_found"], 0)
        s = scan["summary"]
        self.assertEqual(s["total_items"], 15)
        self.assertEqual(s["counts"], {"Receipts": 5, "Warranties": 4, "Manuals": 2, "Duplicates": 2, "Review": 2})
        self.assertEqual(s["spend"], {"KRW": 281700, "USD": 129.99})
        self.assertEqual(s["expiring_soon"], 2)
        self.assertEqual(s["expired"], 1)
        self.assertEqual(s["duplicates"], 2)
        self.assertEqual(s["oversized"], 1)
        self.assertEqual(s["bytes_reclaimable"], 431_882_520)
        self.assertEqual(len(s["proposed_folders"]), 5)
        self.assertEqual(len(scan["items"]), 15)
        tv = next(i for i in scan["items"] if i["name"] == "warranty_samsung_tv_expires_2027-01-09.md")
        self.assertEqual(tv["days_left"], 12)
        self.assertEqual(tv["status"], "expiring_soon")
        self.assertNotIn("_text", tv)

    def test_scan_as_of_override_changes_expiry(self):
        status, scan = http_json(self.app.base, "/api/scan", {"as_of": "2027-12-28"})
        self.assertEqual(status, 200)
        self.assertEqual(scan["as_of"], "2027-12-28")
        self.assertEqual(scan["summary"]["expiring_soon"], 0)
        self.assertEqual(scan["summary"]["expired"], 3)

    def test_scan_rejects_bad_json(self):
        status, body = http_json(self.app.base, "/api/scan", raw=b"{broken")
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        status, body = http_json(self.app.base, "/api/scan", raw=b"[1,2,3]")
        self.assertEqual(status, 400)

    # -- organize ------------------------------------------------------------
    def test_organize_demo_simulates_folders_and_returns_reports(self):
        status, res = http_json(self.app.base, "/api/organize", {})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "demo")
        self.assertTrue(res["simulated"])
        paths = [c["path"] for c in res["created_folders"]]
        self.assertEqual(
            paths,
            [
                "Goblin_Sorted",
                "Goblin_Sorted/2025",
                "Goblin_Sorted/2026",
                "Goblin_Sorted/Manuals",
                "Goblin_Sorted/Review_Duplicates",
                "Goblin_Sorted/2025/Warranties",
                "Goblin_Sorted/2026/Receipts",
                "Goblin_Sorted/2026/Warranties",
            ],
        )
        self.assertTrue(all(c["status"] == "simulated" for c in res["created_folders"]))
        self.assertEqual([u["name"] for u in res["uploads"]], ["goblin_summary.md", "goblin_ledger.json"])
        self.assertTrue(all(u["ok"] and u["status"] == "simulated" for u in res["uploads"]))
        md = res["report"]["markdown"]
        self.assertIn("# 🧾 Box Goblin Dossier", md)
        self.assertIn("₩281,700 · $129.99", md)
        ledger = json.loads(res["report"]["json_text"])
        self.assertEqual(ledger["mode"], "demo")
        self.assertEqual(len(ledger["items"]), 15)
        self.assertEqual(ledger["summary"]["duplicates"], 2)
        self.assertIn("Demo mode", res["note"])

    # -- guardrail -----------------------------------------------------------
    def test_guardrail_demo_simulated_block(self):
        status, res = http_json(self.app.base, "/api/test-delete-guardrail", {})
        self.assertEqual(status, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "demo")
        self.assertTrue(res["simulated"])
        self.assertEqual(res["target"]["id"], "demo-012")
        self.assertEqual(res["target"]["name"], "receipt_emart_2026-12-07 (1).json")
        self.assertEqual(res["request"], {"method": "DELETE", "path": "/2.0/files/demo-012", "authorization_header_sent": False})
        self.assertEqual(res["response"]["status"], 403)
        self.assertTrue(res["response"]["blocked"])
        self.assertTrue(res["gateway_blocked"])
        self.assertTrue(res["file_still_exists"])
        self.assertFalse(res["token_in_sprite"])
        self.assertEqual(res["env_token_keys_found"], 0)
        self.assertIn("Blocked by Sprites Gateway", res["headline"])
        self.assertIn("simulated", res["response"]["body_excerpt"])
        self.assertTrue(res["verify"]["simulated"])

    def test_guardrail_explicit_demo_file_id(self):
        status, res = http_json(self.app.base, "/api/test-delete-guardrail", {"file_id": "demo-013"})
        self.assertEqual(status, 200)
        self.assertEqual(res["target"]["name"], "receipt_starbucks_2026-12-25_copy.txt")
        self.assertEqual(res["request"]["path"], "/2.0/files/demo-013")

    # -- reports -------------------------------------------------------------
    def test_report_markdown_and_json(self):
        status, md_bytes, hdrs = http_raw(self.app.base, "/api/report/markdown")
        self.assertEqual(status, 200)
        md = md_bytes.decode("utf-8")
        self.assertIn("text/markdown", hdrs.get("Content-Type", ""))
        self.assertIn('filename="goblin_summary.md"', hdrs.get("Content-Disposition", ""))
        self.assertIn("# 🧾 Box Goblin Dossier", md)
        self.assertIn("## ⏳ Warranty Watchlist", md)
        self.assertIn("Not run yet", md)

        status, json_bytes, hdrs = http_raw(self.app.base, "/api/report/json")
        self.assertEqual(status, 200)
        self.assertIn("application/json", hdrs.get("Content-Type", ""))
        ledger = json.loads(json_bytes.decode("utf-8"))
        self.assertEqual(ledger["generator"], "Box Receipt & Warranty Goblin")
        self.assertEqual(ledger["connector"], "box")
        self.assertFalse(ledger["token_in_sprite"])
        self.assertEqual(len(ledger["items"]), 15)
        self.assertFalse(ledger["safety"]["deletes_files"])
        self.assertIsNone(ledger["guardrail"])

    def test_report_includes_guardrail_after_test(self):
        http_json(self.app.base, "/api/scan", {})
        http_json(self.app.base, "/api/test-delete-guardrail", {})
        status, md_bytes, _ = http_raw(self.app.base, "/api/report/markdown")
        md = md_bytes.decode("utf-8")
        self.assertIn("`DELETE /2.0/files/demo-012`", md)
        self.assertIn("`403 Forbidden` — BLOCKED", md)
        self.assertIn("Simulated gateway response", md)
        status, json_bytes, _ = http_raw(self.app.base, "/api/report/json")
        ledger = json.loads(json_bytes.decode("utf-8"))
        self.assertEqual(ledger["guardrail"]["target"]["id"], "demo-012")
        self.assertTrue(ledger["guardrail"]["gateway_blocked"])

    def test_report_auto_scans_fresh_state(self):
        # No /api/scan call in this test — report endpoints must work standalone.
        status, body, _ = http_raw(self.app.base, "/api/report/markdown")
        self.assertEqual(status, 200)
        self.assertIn("Total spend / 총 지출 | ₩281,700 · $129.99", body.decode("utf-8"))
        self.assertIsNotNone(server._state["last_scan"])

    def test_report_as_of_query(self):
        status, body, _ = http_raw(self.app.base, "/api/report/markdown?as_of=2027-12-28")
        self.assertEqual(status, 200)
        self.assertIn("As of / 기준일:** 2027-12-28", body.decode("utf-8"))

    # -- generic HTTP ----------------------------------------------------------
    def test_unknown_api_paths(self):
        status, body = http_json(self.app.base, "/api/nope")
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])
        status, body = http_json(self.app.base, "/api/nope", {})
        self.assertEqual(status, 404)

    def test_static_files_and_traversal_guard(self):
        status, body, hdrs = http_raw(self.app.base, "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", hdrs.get("Content-Type", ""))
        status, body, hdrs = http_raw(self.app.base, "/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", hdrs.get("Content-Type", ""))
        status, body, hdrs = http_raw(self.app.base, "/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", hdrs.get("Content-Type", ""))
        status, body, hdrs = http_raw(self.app.base, "/favicon.svg")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", hdrs.get("Content-Type", ""))
        status, body, _ = http_raw(self.app.base, "/..%2fserver.py")
        self.assertEqual(status, 404)
        status, body, _ = http_raw(self.app.base, "/missing.html")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
