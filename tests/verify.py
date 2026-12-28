#!/usr/bin/env python3
"""End-to-end verification for Box Receipt & Warranty Goblin.

Starts `python3 server.py` on 127.0.0.1:8080 in demo mode (no Box connector),
checks the HTTP API, then drives headless Chromium (Playwright) at 390x844 and
1280x800:

  * zero console errors / page errors / failed requests
  * zero horizontal overflow at every stage
  * header shows "DEMO · Sample Inbox", 3 action buttons, EN default
  * Scan -> 4 KPIs + 6 tabs + sorted ledger rows per category
  * Report tab -> Markdown/JSON preview + download links
  * Organize -> simulated folders (8) + uploads (2)
  * Guardrail -> BLOCKED stamp, 403 proof, 0 tokens on Sprite, file untouched
  * EN / KR toggle switches every visible label

Screenshots land in ../screenshots/. Exit code 0 = all checks passed.
Run:  python3 tests/verify.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "screenshots"
PORT = int(os.environ.get("VERIFY_PORT", "8080"))
BASE = f"http://127.0.0.1:{PORT}"
AS_OF = "2026-12-28"

CHECKS: list[dict] = []
METRICS: dict = {}


def check(name: str, cond: bool, detail: object = "") -> bool:
    ok = bool(cond)
    CHECKS.append({"name": name, "ok": ok, "detail": str(detail)[:500]})
    print(("PASS  " if ok else "FAIL  ") + name + (f" — {str(detail)[:220]}" if detail != "" else ""), flush=True)
    return ok


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_json(path: str, payload: object | None = None, raw: bytes | None = None, timeout: float = 15.0):
    url = BASE + path
    if payload is None and raw is None:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
    else:
        data = raw if raw is not None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST"
        )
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


def http_text(path: str, timeout: float = 15.0):
    req = urllib.request.Request(BASE + path)
    with _opener().open(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8"), dict(resp.headers)


def wait_for_health(proc: subprocess.Popen, timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            status, body = http_json("/api/health", timeout=2.0)
            if status == 200 and body.get("ok"):
                return True
        except Exception:
            time.sleep(0.2)
    return False


# ---------------------------------------------------------------------------
# HTTP API checks
# ---------------------------------------------------------------------------
def api_checks() -> None:
    print("\n=== HTTP API checks ===", flush=True)
    status, health = http_json("/api/health")
    METRICS["health"] = health
    check("GET /api/health -> 200 ok", status == 200 and health.get("ok") is True, status)
    check("health.mode == demo (no connector locally)", health.get("mode") == "demo", health.get("mode"))
    check("health.connector == box", health.get("connector") == "box", health.get("connector"))
    check("health.connector_status == unavailable", health.get("connector_status") == "unavailable", health.get("connector_status"))
    check("health.connector_how is null without a Sprite", health.get("connector_how") is None, health.get("connector_how"))
    check("health.token_in_sprite is False", health.get("token_in_sprite") is False)
    check("health.env_token_keys_found == 0", health.get("env_token_keys_found") == 0, health.get("env_token_keys_found"))
    check("health.as_of == 2026-12-28", health.get("as_of") == AS_OF, health.get("as_of"))

    status, inbox = http_json("/api/inbox")
    METRICS["inbox_count"] = inbox.get("count")
    check("GET /api/inbox -> 200 demo", status == 200 and inbox.get("mode") == "demo" and inbox.get("source") == "demo")
    check("demo inbox has 15 messy items", inbox.get("count") == 15, inbox.get("count"))
    check("demo inbox note mentions Sample Inbox", "Sample Inbox" in (inbox.get("note") or ""), inbox.get("note"))
    check("inbox items never expose raw text field", all("text" not in i for i in inbox.get("items", [])))

    status, scan = http_json("/api/scan", {})
    METRICS["scan_summary"] = scan.get("summary")
    s = scan.get("summary") or {}
    check("POST /api/scan -> 200 demo", status == 200 and scan.get("mode") == "demo", status)
    check("scan: 15 items, categories 5/4/2/2/2", s.get("counts") == {"Receipts": 5, "Warranties": 4, "Manuals": 2, "Duplicates": 2, "Review": 2}, s.get("counts"))
    check("scan: spend KRW 281,700 + USD 129.99", s.get("spend") == {"KRW": 281700, "USD": 129.99}, s.get("spend"))
    check("scan: expiring_soon 2, expired 1", (s.get("expiring_soon"), s.get("expired")) == (2, 1))
    check("scan: duplicates 2, oversized 1", (s.get("duplicates"), s.get("oversized")) == (2, 1))
    check("scan: reclaimable 431,882,520 bytes", s.get("bytes_reclaimable") == 431_882_520, s.get("bytes_reclaimable"))
    check("scan: 5 proposed folders", len(s.get("proposed_folders") or []) == 5, s.get("proposed_folders"))
    check("scan: token_in_sprite False", scan.get("token_in_sprite") is False)

    status, scan2 = http_json("/api/scan", {"as_of": "2027-12-28"})
    check(
        "scan as_of override: expiring_soon 0, expired 3",
        status == 200 and scan2["summary"]["expiring_soon"] == 0 and scan2["summary"]["expired"] == 3,
        (scan2.get("summary") or {}).get("status_counts"),
    )

    status, org = http_json("/api/organize", {})
    METRICS["organize"] = {
        "folders": [c["path"] for c in org.get("created_folders", [])],
        "uploads": [{k: u.get(k) for k in ("name", "ok", "status")} for u in org.get("uploads", [])],
    }
    check("POST /api/organize -> 200 simulated demo", status == 200 and org.get("ok") is True and org.get("simulated") is True)
    check("organize: 8 folders simulated", [c["path"] for c in org.get("created_folders", [])] == [
        "Goblin_Sorted",
        "Goblin_Sorted/2025",
        "Goblin_Sorted/2026",
        "Goblin_Sorted/Manuals",
        "Goblin_Sorted/Review_Duplicates",
        "Goblin_Sorted/2025/Warranties",
        "Goblin_Sorted/2026/Receipts",
        "Goblin_Sorted/2026/Warranties",
    ], [c["path"] for c in org.get("created_folders", [])])
    check("organize: 2 uploads simulated ok", [u["name"] for u in org.get("uploads", [])] == ["goblin_summary.md", "goblin_ledger.json"] and all(u["ok"] for u in org["uploads"]))
    check("organize: returns markdown dossier", "# 🧾 Box Goblin Dossier" in org["report"]["markdown"])
    ledger = json.loads(org["report"]["json_text"])
    check("organize: returns ledger JSON with 15 items", len(ledger.get("items", [])) == 15 and ledger.get("connector") == "box")

    status, g = http_json("/api/test-delete-guardrail", {})
    METRICS["guardrail"] = {k: g.get(k) for k in ("mode", "simulated", "gateway_blocked", "blocked", "file_still_exists", "headline", "summary")}
    check("POST /api/test-delete-guardrail -> 200", status == 200 and g.get("ok") is True)
    check("guardrail: simulated demo 403 blocked", g.get("simulated") is True and g.get("gateway_blocked") is True and g["response"]["status"] == 403)
    check("guardrail: real DELETE path for the duplicate", g["request"] == {"method": "DELETE", "path": "/2.0/files/demo-012", "authorization_header_sent": False}, g.get("request"))
    check("guardrail: NO Authorization header sent", g["request"]["authorization_header_sent"] is False)
    check("guardrail: file still exists (untouched)", g.get("file_still_exists") is True)
    check("guardrail: token_in_sprite False / 0 keys", g.get("token_in_sprite") is False and g.get("env_token_keys_found") == 0)
    check("guardrail: body excerpt says blocked_by_sprites_gateway", "blocked_by_sprites_gateway" in g["response"]["body_excerpt"])

    status, md, hdrs = http_text("/api/report/markdown")
    check("GET /api/report/markdown -> 200 text/markdown", status == 200 and "text/markdown" in hdrs.get("Content-Type", ""), hdrs.get("Content-Type"))
    check("markdown has all dossier sections", all(x in md for x in ["## 📊 Summary", "## ⏳ Warranty Watchlist", "## 🧾 Receipts", "## 🛡️ Warranties", "## 📚 Manuals", "## 👯 Duplicates", "## 🗄️ Review", "## 📁 Proposed Folder Tree", "## 😈 Delete Guardrail Proof"]))
    check("markdown includes blocked DELETE proof", "`DELETE /2.0/files/demo-012`" in md and "`403 Forbidden` — BLOCKED" in md)
    status, js, hdrs = http_text("/api/report/json")
    ledger = json.loads(js)
    check("GET /api/report/json -> 200 valid ledger", status == 200 and ledger["generator"] == "Box Receipt & Warranty Goblin" and ledger["guardrail"]["response"]["status"] == 403 and len(ledger["items"]) == 15)

    status, bad = http_json("/api/scan", raw=b"{oops")
    check("POST /api/scan bad JSON -> 400", status == 400 and bad.get("ok") is False, status)


# ---------------------------------------------------------------------------
# Playwright E2E
# ---------------------------------------------------------------------------
OVERFLOW_JS = """
() => {
  const vw = window.innerWidth;
  const doc = document.documentElement;
  const offenders = [];
  for (const el of document.querySelectorAll('body *')) {
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    if (el.closest('[hidden]')) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.right > vw + 1 || r.left < -1) {
      let cls = '';
      try { cls = (typeof el.className === 'string') ? el.className : (el.className && el.className.baseVal) || ''; } catch (e) {}
      offenders.push({tag: el.tagName, cls: String(cls).slice(0, 48), left: Math.round(r.left), right: Math.round(r.right)});
    }
  }
  return {
    vw, clientWidth: doc.clientWidth, scrollWidth: doc.scrollWidth, bodyScrollWidth: document.body.scrollWidth,
    offenderCount: offenders.length, offenders: offenders.slice(0, 8),
  };
}
"""


def find_chromium_libs() -> str | None:
    candidates: list[str] = []
    env_dir = os.environ.get("CHROMIUM_DEPS_DIR", "")
    if env_dir:
        candidates.append(env_dir)
    patterns = [
        "/workspace/work/*/.tmp/chromium-deps/root/usr/lib/x86_64-linux-gnu",
        "/workspace/.tmp/chromium-deps/root/usr/lib/x86_64-linux-gnu",
    ]
    for pat in patterns:
        candidates += sorted(str(p) for p in Path("/").glob(pat.lstrip("/")))
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, "libnspr4.so")):
            return c
    return None


def prepare_chromium_env() -> None:
    if not os.environ.get("LD_LIBRARY_PATH"):
        libs = find_chromium_libs()
        if libs:
            os.environ["LD_LIBRARY_PATH"] = libs
            print(f"(chromium libs: {libs})", flush=True)


def overflow_ok(page, name: str, label: str) -> None:
    ov = page.evaluate(OVERFLOW_JS)
    ok = ov["scrollWidth"] <= ov["clientWidth"] and ov["offenderCount"] == 0
    check(f"[{name}] no horizontal overflow ({label})", ok, json.dumps(ov, ensure_ascii=False)[:320])
    METRICS.setdefault(f"{name}_overflow", {})[label] = ov


def scroll_to(page, selector: str, offset: int = 10) -> None:
    page.evaluate(
        """([sel, off]) => {
            const el = document.querySelector(sel);
            if (!el) return;
            const y = el.getBoundingClientRect().top + window.scrollY - off;
            window.scrollTo(0, Math.max(0, y));
        }""",
        [selector, offset],
    )
    page.wait_for_timeout(280)


def run_viewport(browser, name: str, width: int, height: int) -> None:
    print(f"\n=== Playwright: {name} ({width}x{height}) ===", flush=True)
    context = browser.new_context(
        viewport={"width": width, "height": height}, device_scale_factor=1, locale="en-US"
    )
    page = context.new_page()
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_requests: list[str] = []
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))
    page.on("requestfailed", lambda req: failed_requests.append(f"{req.method} {req.url} :: {req.failure}"))

    mobile = width < 600

    page.goto(BASE + "/", wait_until="networkidle")
    page.wait_for_function("document.querySelector('#mode-badge-text').textContent.includes('DEMO')", timeout=8000)

    # --- initial hero ---
    title = page.locator(".brand-title").inner_text()
    check(f"[{name}] brand title shows Box Goblin", title.strip() == "Box Goblin", title)
    check(f"[{name}] html lang defaults to en", page.evaluate("document.documentElement.lang") == "en")
    badge_cls = page.locator("#mode-badge").get_attribute("class") or ""
    check(f"[{name}] badge shows DEMO · Sample Inbox with demo style", "badge-demo" in badge_cls and "DEMO" in page.locator("#mode-badge-text").inner_text(), badge_cls)
    for btn_id in ("btn-scan", "btn-organize", "btn-guardrail"):
        check(f"[{name}] action button {btn_id} visible", page.locator("#" + btn_id).is_visible())
    footer = page.locator(".site-footer").inner_text()
    check(f"[{name}] footer has Sprite + Box Connector line", "Runs on Fly.io Sprite · Box Connector (OAuth, Zero Tokens on Sprite)" in footer)
    check(f"[{name}] dashboard hidden before scan", page.locator("#dashboard").is_hidden())
    check(f"[{name}] speech bubble greets", "Scan" in page.locator("#goblin-speech").inner_text(), page.locator("#goblin-speech").inner_text())
    overflow_ok(page, name, "hero")
    page.screenshot(path=str(SHOTS / ("01-hero-mobile.png" if mobile else "11-hero-desktop.png")))

    # --- Scan ---
    page.locator("#btn-scan").click()
    page.wait_for_selector("#dashboard:not([hidden])", timeout=8000)
    page.wait_for_function("document.querySelectorAll('#kpi-strip .kpi').length === 4")
    page.wait_for_function("document.querySelectorAll('#tabbar .tab').length === 6")
    page.wait_for_function("document.querySelectorAll('#tab-panel .ledger-row').length === 5", timeout=5000)
    page.wait_for_timeout(700)  # let the happy hop finish

    kpi_spend = page.locator("#kpi-spend").inner_text()
    check(f"[{name}] KPI Total Spend ₩281,700 + $129.99", "₩281,700" in kpi_spend and "$129.99" in kpi_spend, kpi_spend)
    check(f"[{name}] KPI Expiring Soon = 2", page.locator("#kpi-expiring").inner_text().strip() == "2")
    check(f"[{name}] KPI Duplicates = 2", page.locator("#kpi-duplicates").inner_text().strip() == "2")
    check(f"[{name}] KPI Proposed Folders = 5", page.locator("#kpi-folders").inner_text().strip() == "5")
    check(f"[{name}] receipt tab active with 5 rows", page.locator("#tab-receipts").get_attribute("aria-selected") == "true" and page.locator("#tab-panel .ledger-row").count() == 5)
    first_rows = page.locator("#tab-panel .row-name").all_inner_texts()
    check(f"[{name}] receipts include starbucks + coupang", "receipt_starbucks_2026-12-25.txt" in first_rows and "receipt_coupang_2026-12-18.txt" in first_rows, first_rows)
    check(f"[{name}] mascot is happy after scan", page.locator("#mascot-stage").get_attribute("data-mood") == "happy")
    overflow_ok(page, name, "dashboard")
    scroll_to(page, "#dashboard", 10)
    page.screenshot(path=str(SHOTS / ("03-dashboard-mobile.png" if mobile else "02-dashboard-desktop.png")))

    # --- switch tabs ---
    page.locator("#tab-warranties").click()
    page.wait_for_function("document.querySelectorAll('#tab-panel .ledger-row').length === 4", timeout=4000)
    w_names = page.locator("#tab-panel .row-name").all_inner_texts()
    check(f"[{name}] warranties tab has 4 rows, expired LG first", len(w_names) == 4 and w_names[0] == "warranty_lg_aircon_expired.txt", w_names)
    w_text = page.locator("#tab-panel").inner_text()
    check(f"[{name}] warranty chips show expired 40d + 12d left", "expired 40d ago" in w_text and "12d left" in w_text, w_text.replace("\n", " | ")[:220])

    page.locator("#tab-duplicates").click()
    page.wait_for_function("document.querySelectorAll('#tab-panel .ledger-row').length === 2", timeout=4000)
    d_text = page.locator("#tab-panel").inner_text()
    check(f"[{name}] duplicates tab shows copy-of originals", "copy of receipt_emart_2026-12-07.json" in d_text and "duplicate" in d_text, d_text.replace("\n", " | ")[:220])

    page.locator("#tab-review").click()
    page.wait_for_function("document.querySelectorAll('#tab-panel .ledger-row').length === 2", timeout=4000)
    r_text = page.locator("#tab-panel").inner_text()
    check(f"[{name}] review tab flags oversized zip + screenshot", "oversized" in r_text and "family_trip_video_final.zip" in r_text and "IMG_" in r_text, r_text.replace("\n", " | ")[:220])

    page.locator("#tab-manuals").click()
    page.wait_for_function("document.querySelectorAll('#tab-panel .ledger-row').length === 2", timeout=4000)
    check(f"[{name}] manuals tab shows 2 manuals", page.locator("#tab-panel .row-name").count() == 2)

    # --- report preview ---
    page.locator("#tab-report").click()
    page.wait_for_selector("#report-pre", timeout=5000)
    page.wait_for_function("document.querySelector('#report-pre').textContent.includes('Box Goblin Dossier')", timeout=6000)
    report_text = page.locator("#report-pre").inner_text()
    check(f"[{name}] report preview shows markdown dossier", "# 🧾 Box Goblin Dossier" in report_text and "Warranty Watchlist" in report_text, report_text[:120])
    check(f"[{name}] report has download links for both files", page.locator("#dl-markdown").get_attribute("href") == "/api/report/markdown" and page.locator("#dl-markdown").get_attribute("download") == "goblin_summary.md" and page.locator("#dl-json").get_attribute("href") == "/api/report/json")
    overflow_ok(page, name, "report")
    scroll_to(page, ".ledger-card", 10)
    page.screenshot(path=str(SHOTS / ("07-report-mobile.png" if mobile else "06-report-desktop.png")))
    page.locator('[data-report-view="json"]').click()
    page.wait_for_function('document.querySelector("#report-pre").textContent.includes(\'"generator": "Box Receipt & Warranty Goblin"\')', timeout=4000)
    check(f"[{name}] JSON report view shows ledger", '"connector": "box"' in page.locator("#report-pre").inner_text())
    page.locator('[data-report-view="markdown"]').click()

    # --- Organize ---
    page.locator("#btn-organize").click()
    page.wait_for_selector("#organize-panel:not([hidden])", timeout=8000)
    page.wait_for_function("document.querySelectorAll('#organize-folders li').length === 8", timeout=6000)
    page.wait_for_function("document.querySelectorAll('#organize-uploads li').length === 2", timeout=4000)
    org_text = page.locator("#organize-panel").inner_text()
    check(f"[{name}] organize log lists Goblin_Sorted paths", "Goblin_Sorted/2026/Receipts" in org_text and "Goblin_Sorted/2026/Warranties" in org_text and "Goblin_Sorted/Manuals" in org_text, org_text.replace("\n", " | ")[:200])
    check(f"[{name}] organize log shows simulated folders + uploads", org_text.count("simulated") >= 10 and "goblin_summary.md" in org_text and "goblin_ledger.json" in org_text)
    check(f"[{name}] organize mode chip is DEMO · simulated", "DEMO" in page.locator("#organize-mode-chip").inner_text())
    overflow_ok(page, name, "organize")
    scroll_to(page, "#organize-panel", 10)
    page.screenshot(path=str(SHOTS / ("10-organize-mobile.png" if mobile else "10-organize-desktop.png")))

    # --- Guardrail demo ---
    page.locator("#btn-guardrail").click()
    page.wait_for_selector("#guardrail-panel:not([hidden])", timeout=8000)
    page.wait_for_function("document.querySelector('#guardrail-stamp').textContent.trim() === 'BLOCKED'", timeout=6000)
    page.wait_for_function("document.querySelectorAll('#guardrail-proof .proof-item').length === 6", timeout=4000)
    page.wait_for_timeout(650)
    g_text = page.locator("#guardrail-panel").inner_text()
    check(f"[{name}] guardrail stamp says BLOCKED", page.locator("#guardrail-stamp").inner_text().strip() == "BLOCKED")
    check(f"[{name}] guardrail title 'Nice try, Goblin.'", page.locator("#guardrail-title").inner_text() == "Nice try, Goblin.")
    check(f"[{name}] guardrail shows DELETE /2.0/files/demo-012", "DELETE /2.0/files/demo-012" in g_text, g_text.replace("\n", " | ")[:200])
    check(f"[{name}] guardrail shows zero-token proof", "none — 0 tokens on the Sprite" in g_text and "0 secret keys found" in g_text and "0 Box tokens in Sprite env" in g_text)
    check(f"[{name}] guardrail shows 403 blocked + file untouched", "HTTP 403" in g_text and "blocked" in g_text and "yes — untouched" in g_text, g_text.replace("\n", " | ")[:220])
    check(f"[{name}] guardrail sim note visible in demo", page.locator("#guardrail-simnote").is_visible() and "Simulated gateway response" in page.locator("#guardrail-simnote").inner_text())
    check(f"[{name}] mascot is in blocked mood", page.locator("#mascot-stage").get_attribute("data-mood") == "blocked")
    check(f"[{name}] speech bubble says NOPE", "NOPE!" in page.locator("#goblin-speech").inner_text(), page.locator("#goblin-speech").inner_text())
    overflow_ok(page, name, "guardrail")
    scroll_to(page, "#guardrail-panel", 10)
    page.screenshot(path=str(SHOTS / ("05-guardrail-mobile.png" if mobile else "04-guardrail-desktop.png")))

    # also capture the mascot's blocked expression (top of hero)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(250)
    page.screenshot(path=str(SHOTS / ("05b-mascot-blocked-mobile.png" if mobile else "04b-mascot-blocked-desktop.png")))

    # --- Korean toggle ---
    page.locator("#lang-toggle").click()
    page.wait_for_function("document.documentElement.lang === 'ko'", timeout=3000)
    check(f"[{name}] KR: scan button label translated", page.locator("#btn-scan .btn-label").inner_text() == "어질러진 Box 스캔", page.locator("#btn-scan .btn-label").inner_text())
    check(f"[{name}] KR: badge translated", "DEMO · 샘플 보관함" in page.locator("#mode-badge-text").inner_text(), page.locator("#mode-badge-text").inner_text())
    check(f"[{name}] KR: hero title translated", "Box 폴더가 엉망이어도" in page.locator(".hero-title").inner_text(), page.locator(".hero-title").inner_text())
    check(f"[{name}] KR: KPI label translated", page.locator("#kpi-card-spend .kpi-label").inner_text() == "총 지출", page.locator("#kpi-card-spend .kpi-label").inner_text())
    check(f"[{name}] KR: guardrail title translated", page.locator("#guardrail-title").inner_text() == "아깝다, 도깨비.", page.locator("#guardrail-title").inner_text())
    check(f"[{name}] KR: speech bubble translated", "안 돼!" in page.locator("#goblin-speech").inner_text(), page.locator("#goblin-speech").inner_text())
    check(f"[{name}] KR: tab label translated", "보고서" in page.locator("#tabbar").inner_text())
    check(f"[{name}] KR: footer sub translated", "정리만 하고 지우지 않는다" in page.locator(".footer-sub").inner_text(), page.locator(".footer-sub").inner_text())
    overflow_ok(page, name, "korean")
    page.screenshot(path=str(SHOTS / ("09-korean-mobile.png" if mobile else "08-korean-desktop.png")))
    scroll_to(page, "#guardrail-panel", 10)
    overflow_ok(page, name, "korean-guardrail")
    page.screenshot(path=str(SHOTS / ("09b-korean-guardrail-mobile.png" if mobile else "08b-korean-guardrail-desktop.png")))

    # toggle back to EN
    page.evaluate("window.scrollTo(0, 0)")
    page.locator("#lang-toggle").click()
    page.wait_for_function("document.documentElement.lang === 'en'", timeout=3000)
    check(f"[{name}] toggle back to EN restores labels", page.locator("#btn-scan .btn-label").inner_text() == "Scan Messy Box", page.locator("#btn-scan .btn-label").inner_text())

    # full-page panorama (desktop only)
    if not mobile:
        page.screenshot(path=str(SHOTS / "12-fullpage-desktop.png"), full_page=True)

    # --- errors ---
    check(f"[{name}] console errors == 0", len(console_errors) == 0, "; ".join(console_errors[:3]))
    check(f"[{name}] page errors == 0", len(page_errors) == 0, "; ".join(page_errors[:3]))
    check(f"[{name}] failed requests == 0", len(failed_requests) == 0, "; ".join(failed_requests[:3]))
    METRICS[f"{name}_errors"] = {"console": console_errors[:5], "page": page_errors[:5], "failed_requests": failed_requests[:5]}
    context.close()


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    for old in SHOTS.glob("*.png"):
        old.unlink()
    log_path = SHOTS / "server-verify.log"
    env = dict(os.environ)
    env["PORT"] = str(PORT)
    env["GOBLIN_AS_OF"] = AS_OF
    for k in ("BOX_GATEWAY_URL", "BOX_FOLDER_ID", "SPRITES_GATEWAY_LIST_URL", "SPRITES_LIST_URL"):
        env.pop(k, None)
    env["PATH"] = ""  # make sure no sprite-env is found -> demo mode
    log_file = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=str(ROOT), env=env, stdout=log_file, stderr=subprocess.STDOUT)
    browser = None
    try:
        if not wait_for_health(proc):
            print("FAIL  server did not become healthy on", BASE, flush=True)
            print(log_path.read_text(encoding="utf-8", errors="replace")[-2000:])
            return 1
        check("server started on 127.0.0.1:%d (demo mode)" % PORT, True)

        api_checks()

        prepare_chromium_env()
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            METRICS["browser"] = browser.version
            run_viewport(browser, "mobile", 390, 844)
            run_viewport(browser, "desktop", 1280, 800)
            browser.close()
            browser = None
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        check("verify.py ran without unexpected exception", False, f"{type(exc).__name__}: {exc}")
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        log_file.close()
        print("\nserver stopped; log ->", log_path, flush=True)

    failed = [c for c in CHECKS if not c["ok"]]
    report = {
        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        "base_url": BASE,
        "total_checks": len(CHECKS),
        "passed": len(CHECKS) - len(failed),
        "failed": len(failed),
        "checks": CHECKS,
        "metrics": METRICS,
        "screenshots": sorted(p.name for p in SHOTS.glob("*.png")),
    }
    (SHOTS / "verify-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n================ SUMMARY ================")
    print(f"checks: {report['passed']}/{report['total_checks']} passed, {report['failed']} failed")
    print("screenshots:", ", ".join(report["screenshots"]))
    print("report:", SHOTS / "verify-report.json")
    if failed:
        print("\nFAILED CHECKS:")
        for c in failed:
            print(" -", c["name"], "—", c["detail"])
        return 1
    print("ALL CHECKS PASSED ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
