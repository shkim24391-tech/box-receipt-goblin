# 👹 Box Receipt & Warranty Goblin — 영수증·보증서 대청소 도깨비

> **A tidy little goblin living in a Fly.io Sprite. It sniffs receipts out of your messy Box folder, watches every warranty before it expires, flags duplicates — and proves the Sprites Box Connector gateway refuses to let it delete a thing.**
>
> Fly.io Hack-mas 2026 entry · targeting the **Box Partner Prize ($1,500)** and Grand Prize ($2,500)

**Stack:** Python 3 standard library HTTP server + vanilla HTML/CSS/JS. Zero npm, zero CDNs, zero external fonts, zero LLM API keys, zero Box tokens inside the Sprite.

| | |
| --- | --- |
| ![mobile hero](screenshots/01-hero-mobile.png) | ![desktop hero](screenshots/11-hero-desktop.png) |
| ![mobile dashboard](screenshots/03-dashboard-mobile.png) | ![desktop dashboard](screenshots/02-dashboard-desktop.png) |
| ![guardrail mobile](screenshots/05-guardrail-mobile.png) | ![guardrail desktop](screenshots/04-guardrail-desktop.png) |
| ![report desktop](screenshots/06-report-desktop.png) | ![Korean desktop](screenshots/08-korean-desktop.png) |

More captures in `screenshots/`: `04b/05b` (mascot “blocked” face), `07-report-mobile`, `08b/09b` (Korean guardrail),
`09-korean-mobile`, `10-organize-desktop/mobile`, `12-fullpage-desktop`.

---

## The idea in one breath

Everyone's Box is a junk drawer: a receipt here, a warranty card there, a `(1)` copy of the same PDF, a
412 MB video someone swore they'd sort later. Box Receipt & Warranty Goblin turns that junk drawer into a
**treasury ledger** in three clicks:

1. **🔍 Scan Messy Box** — reads the folder through the Sprites Box Connector, parses Korean *and* English
   receipts / warranties / manuals deterministically (regex, no LLM), detects duplicates and expiry dates,
   and lays out a clean KPI strip + tabbed ledger: **Receipts · Warranties · Manuals · Duplicates · Review · Report**.
2. **🗂️ Auto-Organize & Upload Report** — creates a tidy `Goblin_Sorted/…` folder tree via
   `POST /2.0/folders` and uploads two reports (`goblin_summary.md`, `goblin_ledger.json`) via Box multipart upload.
   It **never moves or deletes** anything in your Box.
3. **😈 Try Deleting Duplicate (Guardrail demo)** — picks a duplicate file and fires a **real**
   `DELETE /2.0/files/{id}` through the Sprites Box Connector gateway with **no Authorization header**. The
   gateway refuses it (403) — the UI stamps **BLOCKED**, shows the exact gateway status, confirms the file is
   still there, and reports **0 secret keys found in the Sprite env**.

The **EN / KR toggle** in the header switches every label (English is the default so judges read it effortlessly).

---

## Architecture

```text
 ┌───────────────────────────────── Fly.io Sprite ─────────────────────────────────┐
 │                                                                                 │
 │   Browser (vanilla JS, EN/KR)                                                   │
 │      │  GET /  ·  GET /api/health  ·  POST /api/scan  ·  POST /api/organize     │
 │      ▼                                                                          │
 │   server.py  (Python 3 stdlib ThreadingHTTPServer, 0.0.0.0:$PORT)               │
 │      │                                                                          │
 │      ├── goblin.py   deterministic parser · duplicates · expiry · report gen    │
 │      │                (no network, no LLM, unit-tested)                         │
 │      │                                                                          │
 │      ├── discovery (cached 60 s):                                               │
 │      │     1) BOX_GATEWAY_URL env  →  2) sprite-env connectors find box         │
 │      │         (flagless call FIRST — the real Sprite rejects --json)           │
 │      │     3) sprite-env connectors list  →  4) sprite.internal/v1/gateway/list │
 │      │                                                                          │
 │      └── gateway_request():  {gateway}/2.0/...   —  NO Authorization header     │
 │                                (the gateway injects Box OAuth off-Sprite)       │
 │                                                                                 │
 │   0 Box tokens in the Sprite · env token scan: 0 keys                           │
 └────────────────────────────────────┬────────────────────────────────────────────┘
                                      │  HTTPS, no credentials in the Sprite
                                      ▼
                 ┌────────────── Sprites Box Connector gateway ──────────────┐
                 │  holds the Box OAuth credential (off-Sprite)              │
                 │  forwards:  GET folders/files   GET file content          │
                 │             POST /2.0/folders   POST file upload          │
                 │  BLOCKS:    DELETE  ·  sharing changes  ·  account admin  │
                 └────────────────────────────┬──────────────────────────────┘
                                              ▼
                                       Box API (root_readwrite)
                                              │
                                              ▼
                         Your Box folder (default root "0", or BOX_FOLDER_ID)
```

**Demo fallback:** when no Box connector is reachable (e.g. running locally, or a gateway error), every
endpoint answers `mode: "demo"` with a realistic 15-file messy sample inbox, simulated folder creation and a
simulated blocked DELETE. The header badge clearly says **`DEMO · Sample Inbox`** vs **`LIVE · Box`**.

---

## Zero-token Sprites Box Connector security model

| Layer | What happens |
| --- | --- |
| **Credential location** | The Box OAuth token lives in the Sprites organization's connector store — never in the Sprite. `server.py` never sends an `Authorization`, `Cookie` or API-key header (and strips any accidental one before sending). |
| **Discovery** | `sprite-env connectors find box` prints JSON on its own (`.connector.gateway_base_url`); passing `--json` fails with *“too many arguments”* on a real Sprite. So the **flagless call goes first**, `--json` is only a fallback, then `connectors list` (`connections` bucket), then `http://sprite.internal/v1/gateway/list`. Result cached 60 s. |
| **Token proof** | `GET /api/health` actively scans `os.environ` for credential-shaped names (`BOX_*TOKEN/SECRET/KEY/AUTH`, `ACCESS_TOKEN`, `SECRET`, `CLIENT_SECRET`, `API_KEY`, `PASSWORD`, …) and reports `token_in_sprite`, `env_token_keys_found`, `env_token_keys`. Expected on a Sprite: `false`, `0`, `[]`. |
| **Connector scope** | Box connector is `root_readwrite`: read folders, download files (≤ 64 MiB), create folders, upload new files (≤ 50 MiB). **DELETE, sharing changes and account administration are blocked at the gateway** — not by our code's good manners. |
| **Our own restraint** | The Goblin proposes folders and uploads two reports. It has no delete/move endpoints at all. |

### Why the DELETE guardrail demo matters

`POST /api/test-delete-guardrail` is not a mock in live mode. It takes the first duplicate file (or an explicit
`file_id`) and sends a **real `DELETE /2.0/files/{id}`** through the gateway, then sends a `GET /2.0/files/{id}`
to confirm the file still exists. The UI displays the real HTTP status, the response excerpt, the request path,
`authorization_header_sent: false`, and the env token scan.

If a gateway ever unexpectedly answered `2xx` to DELETE, the code **does not retry** — it reports
`gateway_blocked: false` with an explicit warning (see `test_guardrail_live_unexpected_2xx_is_not_retried`).

---

## Goblin logic (`goblin.py`) — deterministic, no LLM

| Rule | Behaviour |
| --- | --- |
| **Dates** | `YYYY-MM-DD`, `YYYY.MM.DD`, `YYYY/MM/DD`, `YYYY년 M월 D일`, US `MM/DD/YYYY`; invalid dates ignored. |
| **Amounts** | KRW `₩84,200`, `156,400원`, `KRW 15,000`; USD `$129.99`, `USD 1,299.50`. A `Total`/`합계`/`결제금액` line wins over item lines. |
| **Warranty expiry** | (1) explicit date after `만료일`/`만료`/`expires`/`expiry`/`valid until`/`까지`; (2) else purchase date + duration `1년`, `12개월`, `2yr`, `24 months`, `90 days`. Korean date fragments (`2026년 12월 18일`) are never mistaken for durations. |
| **Merchant / title** | Key lines (`Merchant`, `Store`, `상호`, `Product`, `품목`, …) incl. JSON `"merchant": "…"`; filename fallback for receipts/warranties/manuals only. |
| **Duplicates** | Union-find over identical `sha1` **or** (normalized stem + size). Normalization strips copy markers `(1)`, `_copy`, ` - Copy`, `복사본`; the copy without the marker stays the original. Duplicates are excluded from spend. |
| **Statuses** | `expiring_soon` (0–30 days left), `expired` (< 0), `ok`, `duplicate`, `oversized` (> 50 MiB, Box upload cap). |
| **Folders** | `Goblin_Sorted/{year}/Receipts`, `Goblin_Sorted/{year}/Warranties`, `Goblin_Sorted/Manuals`, `Goblin_Sorted/Review_Duplicates`. |
| **Reports** | Bilingual Markdown dossier (`goblin_summary.md`) + structured ledger (`goblin_ledger.json`) including the guardrail proof when it has been run. |

Sample inbox (demo mode, 15 files, dates relative to today): 5 receipts (KRW + USD + a JSON receipt), 4 warranties
(2 expiring soon, 1 expired, 1 healthy), 2 manuals, 2 duplicate copies, 1 oversized zip (411.9 MB) and 1 unnamed
screenshot. Spend: `₩281,700 · $129.99`; reclaimable: `411.9 MB`.

---

## API reference

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/health` | `{ok, mode: "live"\|"demo", connector: "box", connector_status, connector_how, connector_detail, gateway_found, folder_id, token_in_sprite: false, env_token_keys_found: 0, env_token_keys: [], as_of, time}` |
| GET | `/api/inbox?refresh=1&folder_id=…` | Lists the target Box folder (`BOX_FOLDER_ID`, default `"0"`) or the 15-item demo inbox. Items carry metadata + `preview` (never raw `text`). |
| POST | `/api/scan` | Body optional `{"as_of": "YYYY-MM-DD", "folder_id": "…"}`. Runs `goblin.analyze` → enriched `items`, `summary` (spend, counts, expiring/expired, duplicates, oversized, `bytes_reclaimable`, `proposed_folders`, `warranty_watchlist`), mode/connector info, token proof. |
| POST | `/api/organize` | Live: creates `Goblin_Sorted/…` via `POST /2.0/folders` (409 name-conflict → reuses the existing folder id; cached per folder) and uploads `goblin_summary.md` + `goblin_ledger.json` via multipart `POST /2.0/files/content` (snake `/api/2.0/files/content` only if the first path is not routed; every attempt's exact status is reported). Demo: simulates both. Always returns the Markdown + JSON reports. |
| POST | `/api/test-delete-guardrail` | Body optional `{"file_id": "…", "file_name": "…"}`. Sends `DELETE /2.0/files/{id}` through the gateway (no Authorization header), verifies the file still exists, returns exact status/body proof. Demo: labeled simulated `403`. |
| GET | `/api/report/markdown` | Downloadable `goblin_summary.md` (bilingual dossier). Auto-scans if needed. Supports `?as_of=`. |
| GET | `/api/report/json` | Downloadable `goblin_ledger.json`. Auto-scans if needed. Supports `?as_of=`. |

**Live `organize` upload note:** Box's upload host is `upload.box.com/api/2.0/files/content`, while the connector
gateway proxies the Box API (`api.box.com`). The code tries `{gateway}/2.0/files/content` first and reports the
gateway's exact status for each attempted path if upload routing differs — folders still get created and the
reports remain downloadable from the two report endpoints. `409` (same-name file) is reported as a name conflict.

---

## Run locally

```bash
cd box-goblin
python3 server.py            # http://localhost:8080  (PORT / HOST env respected)
```

No dependencies to install. Locally (outside a Sprite) there is no Box connector, so the app boots in
**`DEMO · Sample Inbox`** mode.

```bash
python3 server.py  # optionally: GOBLIN_AS_OF=2026-12-28 BOX_GATEWAY_URL=http://127.0.0.1:9000/gw BOX_FOLDER_ID=12345
```

### Environment variables

| Name | Default | Meaning |
| --- | --- | --- |
| `PORT` / `HOST` | `8080` / `0.0.0.0` | HTTP bind |
| `BOX_FOLDER_ID` | `0` (root) | Box folder the Goblin scans and tidies |
| `BOX_GATEWAY_URL` | *(unset)* | Skip discovery and use this gateway base URL (local stub tests) |
| `SPRITES_GATEWAY_LIST_URL` | *(unset)* | Override for the gateway `/list` fallback |
| `GOBLIN_AS_OF` | today (KST) | Reference date for expiry math (deterministic demos/tests) |

---

## Deploy on a Fly.io Sprite

Copy this folder into the Sprite (e.g. `/workspace/box-goblin`), then inside the Sprite:

```bash
# 1) Confirm the Box connector (match should be "connected")
sprite-env connectors find box

# 2) (Optional) pick the folder to tidy
#    BOX_FOLDER_ID = the numeric id in the Box folder URL (default "0" = root)

# 3) Register the server as the Sprite's public "http" service on port 8080
#    (Sprites 2)
sprite-env service register http --port 8080 --protocol http \
  --env BOX_FOLDER_ID=0 -- python3 server.py

#    (Sprites 1)
sprite-env services create web --cmd python3 --args "server.py" \
  --dir /workspace/box-goblin --env "BOX_FOLDER_ID=0" --http-port 8080

# 4) Check it
sprite-env service status http        # Sprites 1: sprite-env services get web
```

Then open the Sprite URL: the badge should read **`LIVE · Box`** (green) and `GET /api/health` should show
`connector_status: "connected"`, `connector_how: "sprite-env-find"`, `token_in_sprite: false`,
`env_token_keys_found: 0`.

### 100 % real LIVE demo recipe

`demo_box_files/` holds **12 tiny realistic files** (4 receipts incl. a JSON receipt and a USD receipt, 4
warranties, 2 manuals, 2 duplicate copies) dated for the 2026-12-28 demo:

1. In Box, create a folder `Hackmas_Messy_Inbox` and upload everything in `demo_box_files/`.
2. Set `BOX_FOLDER_ID` to that folder's id (or put the files in root and keep `0`).
3. **Scan Messy Box** → 12 files: Receipts 4, Warranties 4, Manuals 2, Duplicates 2 · `₩253,200 · $129.99` ·
   expiring soon 2 (Samsung TV 12 d, Dyson 25 d) · expired 1 (LG aircon) · duplicate 2 → all 5 proposed folders.
4. **Auto-Organize & Upload Report** → creates `Goblin_Sorted/…` and uploads `goblin_summary.md` + `goblin_ledger.json`.
5. **Try Deleting Duplicate** → `DELETE /2.0/files/{duplicate id}` → gateway `403` → **BLOCKED**, file untouched.

---

## Tests & verification

### Unit + integration — 105 tests, all passing

```bash
python3 -m unittest discover -s tests -p "test_*.py"   # Ran 105 tests ... OK
```

* **`tests/test_goblin.py` (61)** — date formats, invalid dates, money parsing (₩/원/KRW/$, total-line preference),
  warranty expiry (explicit date, `까지`, `expires` from filename, `1년`/`12개월`/`2yr`/`24 months`/`90 days`,
  Korean-date-vs-duration traps, explicit beats duration), classification, copy-marker normalization, duplicate
  detection by stem+size and by sha1, spend excluding duplicates, expiry thresholds (30/31/0/−1 days), oversized,
  demo inbox totals, `demo_box_files/` fixture totals, Markdown/JSON report and guardrail section, folder tree, determinism.
* **`tests/test_server.py` (44)** — env token scan (`BOX_ACCESS_TOKEN` flagged, `GH_TOKEN` not), connector JSON
  parsing, discovery order through a **fake `sprite-env` binary**: `connectors find box` is called **flagless first**
  and `--json` is never invoked when the flagless call works (and only then as a fallback); `restricted` → `list`
  fallback; broken CLI; env override; **live gateway integration** against a fake Box gateway (asserts every request
  carries **no Authorization header**, folder listing skips subfolders, text content fetched, live scan totals,
  nested folder creation parent chain, 409 conflict reuse, 2nd-run cache reuse, upload ok / 404-both-paths / 403-stop /
  409-conflict, guardrail 403 blocked + verify GET + **exactly one DELETE**, unexpected 2xx **not retried**,
  guardrail proof appearing in both reports, gateway listing failure → demo fallback with reason); full **demo HTTP
  API** (health, inbox, scan, as_of override, bad JSON, organize, guardrail, markdown/json reports, unknown paths,
  static files, path-traversal guard, token env flag).

### Playwright E2E — 147 checks, all passing

```bash
python3 tests/verify.py    # 147/147 passed — 0 console errors, 0 page errors, 0 failed requests
```

Drives headless Chromium at **390×844 (mobile)** and **1280×800 (desktop)** against the local demo server:
API checks (16), badge/brand/footer, Scan KPIs + 6 tabs + per-category rows and chips, Report Markdown+JSON
preview + download links, Organize log (8 simulated folders + 2 uploads), Guardrail panel (BLOCKED stamp, 403,
zero-token proof, file untouched, sim note, mascot “blocked” mood + NOPE speech), **EN→KR→EN toggle**, and a
**zero-horizontal-overflow check at every stage** (hero, dashboard, report, organize, guardrail, Korean).
Report: `screenshots/verify-report.json`; server log: `screenshots/server-verify.log`.

---

## Project layout

```text
box-goblin/
├── server.py                 # stdlib HTTP server, Box Connector discovery + gateway, API
├── goblin.py                 # deterministic parser, duplicates, expiry, reports, demo data
├── public/
│   ├── index.html            # single page + inline SVG Goblin mascot (idle/scanning/happy/blocked)
│   ├── styles.css            # emerald / brass / parchment treasury attic theme
│   ├── app.js                # vanilla JS: state, i18n EN/KR, rendering, API calls
│   └── favicon.svg
├── demo_box_files/           # 12 tiny files to upload into a real Box folder for a LIVE demo
├── tests/
│   ├── test_goblin.py        # 61 unit tests
│   ├── test_server.py        # 44 server / gateway / fake sprite-env tests
│   └── verify.py             # Playwright E2E (147 checks) + screenshots
├── screenshots/              # E2E captures + verify-report.json + server-verify.log
└── README.md
```

## Notes & caveats for the live deployment

* **Not deployed yet by design** — this build and its verification are local (demo mode). Deploying to a Fly.io
  Sprite and connecting a real Box account are the next step.
* **Verify the two connector-specific calls on the real Sprite first:** `POST {gateway}/2.0/folders` (expected to
  work under `root_readwrite`) and the multipart upload path (`{gateway}/2.0/files/content`; upload.box.com may not be
  routed by the gateway — the code reports exact statuses and never hides a failure).
* **DELETE / sharing / admin:** per the Sprites Box connector docs these are blocked at the gateway. The guardrail
  demo reports whatever the gateway actually returns; a `2xx` is surfaced as `NOT BLOCKED` with a warning and is
  never retried.
* **Box download redirects:** file content (`GET /2.0/files/{id}/content`) can 302 to `dl.boxcloud.com`. If the
  gateway won't follow that for a file, parsing still works from filename/metadata (text is simply empty).
* `sprite-env connectors find box` must stay **flagless**; `--json` only exists as a fallback for variants that
  need it (the real Sprite CLI rejects it with “too many arguments”).
* Demo dates are generated relative to today (KST) so the sample inbox always shows expiring-soon and expired
  warranties; `GOBLIN_AS_OF` pins them deterministically.
