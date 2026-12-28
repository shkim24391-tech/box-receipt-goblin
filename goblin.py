"""goblin.py — deterministic receipt & warranty parsing for Box Goblin.

Pure standard library, no network, no LLM, no randomness. Every function is
deterministic for a given input + ``as_of`` date so the whole pipeline can be
unit-tested and replayed.

Concepts
--------
* Files are classified into: Receipts, Warranties, Manuals, Duplicates, Review.
* Warranty expiry comes from an explicit date (``만료일`` / ``expires`` …) or
  from a purchase date plus a warranty duration (``보증기간 12개월`` / ``2yr``).
* Statuses: ``expiring_soon`` (<= 30 days), ``expired``, ``ok``, ``duplicate``,
  ``oversized`` (>= 50 MiB, Box's upload cap).
* The Goblin only proposes tidy folders under ``Goblin_Sorted/`` — it never
  deletes or moves anything.
"""

from __future__ import annotations

import calendar
import hashlib
import re
import unicodedata
from datetime import date, timedelta

VERSION = "1.0.0"
GENERATOR = "Box Receipt & Warranty Goblin"

EXPIRING_SOON_DAYS = 30
OVERSIZED_BYTES = 50 * 1024 * 1024  # Box upload limit is 50 MiB
MAX_TEXT_CHARS = 64 * 1024

CATEGORIES = ("Receipts", "Warranties", "Manuals", "Duplicates", "Review")
STATUSES = ("expiring_soon", "expired", "ok", "duplicate", "oversized")

FOLDER_ROOT = "Goblin_Sorted"
FOLDER_MANUALS = f"{FOLDER_ROOT}/Manuals"
FOLDER_REVIEW = f"{FOLDER_ROOT}/Review_Duplicates"

_INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|]')


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def human_bytes(n: int | float | None) -> str:
    """Format a byte count like ``411.9 MB`` (1024-based, 1 decimal)."""
    try:
        value = float(n or 0)
    except (TypeError, ValueError):
        return "0 B"
    if value < 0:
        value = 0.0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TB"  # pragma: no cover - unreachable


def add_months(d: date, months: int) -> date:
    """Calendar-aware month arithmetic (Jan 31 + 1 month -> Feb 28/29)."""
    total = (d.year * 12 + (d.month - 1)) + months
    year, month0 = divmod(total, 12)
    month = month0 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _clean_value(value: str) -> str:
    v = value.strip()
    v = re.sub(r"^[\"'`*_\s]+|[\"'`*_,;\s]+$", "", v)
    v = re.sub(r"\s+", " ", v)
    return v[:120]


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------
_RE_ISO_DATE = re.compile(r"(?<!\d)(\d{4})\s*[-./]\s*(\d{1,2})\s*[-./]\s*(\d{1,2})(?!\d)")
_RE_KO_DATE = re.compile(r"(?<!\d)(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_RE_US_DATE = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)")


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def find_dates(text: str) -> list[dict]:
    """Return every valid date found in ``text`` sorted by position.

    Supports ``YYYY-MM-DD``, ``YYYY.MM.DD``, ``YYYY/MM/DD``, ``YYYY년 M월 D일``
    and US ``MM/DD/YYYY``.
    """
    if not text:
        return []
    found: list[dict] = []
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8", "replace")
    for m in _RE_ISO_DATE.finditer(text):
        dt = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if dt:
            found.append({"date": dt, "start": m.start(), "end": m.end(), "raw": m.group(0)})
    for m in _RE_KO_DATE.finditer(text):
        dt = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if dt:
            found.append({"date": dt, "start": m.start(), "end": m.end(), "raw": m.group(0)})
    for m in _RE_US_DATE.finditer(text):
        dt = _safe_date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        if dt:
            found.append({"date": dt, "start": m.start(), "end": m.end(), "raw": m.group(0)})
    found.sort(key=lambda x: (x["start"], x["end"]))
    # Drop duplicates on the same span
    deduped: list[dict] = []
    last_end = -1
    for item in found:
        if item["start"] >= last_end:
            deduped.append(item)
            last_end = item["end"]
    return deduped


def parse_date(text: str) -> date | None:
    """First valid date in ``text`` or ``None``."""
    ds = find_dates(text)
    return ds[0]["date"] if ds else None


# ---------------------------------------------------------------------------
# Amounts
# ---------------------------------------------------------------------------
_KRW_NUM = r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"
_RE_KRW_1 = re.compile(r"(?:₩|KRW\s*)\s*" + _KRW_NUM + r"\s*원?")
_RE_KRW_2 = re.compile(r"(?<![0-9.,])" + _KRW_NUM + r"\s*원")
_USD_NUM = r"([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)"
_RE_USD = re.compile(r"(?:US\$|\$|USD\s*)\s*" + _USD_NUM)

_TOTAL_LINE_RE = re.compile(
    r"(?i)(grand\s*total|\btotal\b|합계|총액|결제\s*금액|결제금액|amount\s*due|amount\s*paid|\bpaid\b|"
    r"청구\s*금액|합계\s*금액|최종\s*금액)"
)


def _raw_amounts(text: str) -> list[dict]:
    out: list[dict] = []
    for m in _RE_KRW_1.finditer(text):
        try:
            val = int(m.group(1).replace(",", ""))
        except ValueError:
            continue
        out.append({"currency": "KRW", "amount": val, "raw": m.group(0).strip(), "start": m.start(), "end": m.end()})
    for m in _RE_KRW_2.finditer(text):
        try:
            val = int(m.group(1).replace(",", ""))
        except ValueError:
            continue
        out.append({"currency": "KRW", "amount": val, "raw": m.group(0).strip(), "start": m.start(), "end": m.end()})
    for m in _RE_USD.finditer(text):
        try:
            val = round(float(m.group(1).replace(",", "")), 2)
        except ValueError:
            continue
        out.append({"currency": "USD", "amount": val, "raw": m.group(0).strip(), "start": m.start(), "end": m.end()})
    out.sort(key=lambda x: (x["start"], -x["end"]))
    deduped: list[dict] = []
    last_end = -1
    for item in out:
        if item["start"] >= last_end:
            deduped.append(item)
            last_end = item["end"]
    return deduped


def extract_amounts(text: str) -> list[dict]:
    """All currency amounts in ``text`` in reading order (KRW ``₩``/``원``, USD ``$``)."""
    if not text:
        return []
    return _raw_amounts(text)


def parse_amount(text: str) -> dict | None:
    """Pick the most likely payable amount: prefer a ``Total``/``합계`` line."""
    if not text:
        return None
    for line in text.splitlines():
        if _TOTAL_LINE_RE.search(line):
            amounts = _raw_amounts(line)
            if amounts:
                picked = amounts[-1]
                return {"amount": picked["amount"], "currency": picked["currency"], "raw": picked["raw"]}
    amounts = _raw_amounts(text)
    if not amounts:
        return None
    picked = amounts[0]
    return {"amount": picked["amount"], "currency": picked["currency"], "raw": picked["raw"]}


# ---------------------------------------------------------------------------
# Merchant / title
# ---------------------------------------------------------------------------
_MERCHANT_LINE_RE = re.compile(
    r'(?im)^\s*[-*•]?\s*["\']?(?:merchant|store|vendor|seller|shop|상호|가맹점|판매자|업체|상점)["\']?\s*[:：]\s*(.+?)\s*,?\s*$'
)
_TITLE_LINE_RE = re.compile(
    r'(?im)^\s*[-*•]?\s*["\']?(?:item|items?|product|title|제품|품목|상품명|상품)["\']?\s*[:：]\s*(.+?)\s*,?\s*$'
)
_HEADING_RE = re.compile(r"(?m)^\s*#{1,3}\s+(.+?)\s*$")

_MERCHANT_ALIASES = {
    "coupang": "Coupang",
    "samsung": "Samsung",
    "lg": "LG",
    "apple": "Apple",
    "emart": "emart",
    "baemin": "Baemin",
    "starbucks": "Starbucks",
    "amazon": "Amazon",
    "dyson": "Dyson",
    "naver": "NAVER",
    "ikea": "IKEA",
    "gmarket": "Gmarket",
    "kakao": "Kakao",
    "coupangpay": "Coupang Pay",
}
_NAME_STOPWORDS = {
    "manual", "guide", "user", "receipt", "warranty", "invoice", "copy", "scan", "file",
    "final", "img", "image", "photo", "screenshot", "screen", "shot", "document", "doc",
    "pdf", "txt", "md", "json", "csv", "zip", "new", "old", "install", "quick", "start",
    "expires", "expired", "expiry", "certificate", "card", "order", "my", "the", "and",
    "for", "of", "to", "2025", "2026", "2027",
}


def extract_merchant(text: str, name: str = "") -> str | None:
    """Merchant from an explicit key line, else the first meaningful filename token."""
    if text:
        m = _MERCHANT_LINE_RE.search(text)
        if m:
            val = _clean_value(m.group(1))
            if val:
                return val[:80]
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name or "")
    tokens = [t for t in re.split(r"[_\-\s.]+", stem) if t]
    for tok in tokens:
        low = tok.lower()
        if not tok or low in _NAME_STOPWORDS:
            continue
        if re.fullmatch(r"\d[\d\-./]*", tok):
            continue
        if len(tok) < 2:
            continue
        return _MERCHANT_ALIASES.get(low, tok.capitalize() if tok.isascii() else tok)
    return None


def extract_title(text: str, name: str = "") -> str | None:
    """Short product/item title from a key line or a Markdown heading."""
    if text:
        m = _TITLE_LINE_RE.search(text)
        if m:
            val = _clean_value(m.group(1))
            if val:
                return val[:100]
        h = _HEADING_RE.search(text)
        if h:
            val = _clean_value(h.group(1))
            if val:
                return val[:100]
    return None


# ---------------------------------------------------------------------------
# Warranty expiry
# ---------------------------------------------------------------------------
_WARRANTY_KW_RE = re.compile(r"(?i)(warranty|guarantee|품질\s*보증|보증|after[-\s]?service|a/s)")
_EXPIRY_KW_RE = re.compile(
    r"(?i)(warranty[\s_-]*expir(?:y|es|ation)|expir(?:y|es|ation)[\s_-]*date|expires?|expiry|expiration|"
    r"valid\s*(?:until|thru|through|till|to)|good\s*until|until|"
    r"보증[\s_-]*만료(?:일)?|만료일|만료|유효기간|보증\s*종료일|종료일)"
)
_PURCHASE_LINE_RE = re.compile(
    r"(?i)(purchase\s*date|purchased|bought|order\s*date|order\s*placed|구매일|구입일|결제일|거래일|주문일|시작일)"
)
_RE_DUR_EN = re.compile(r"(?i)(\d+)\s*(years?|yrs?|months?|mos?|weeks?|wks?|days?)(?![a-z])")
_RE_DUR_KO = re.compile(r"(\d+)\s*(년|개월|달|주|일)")

_EN_UNIT_MONTHS = {"year": 12, "years": 12, "yr": 12, "yrs": 12, "month": 1, "months": 1, "mo": 1, "mos": 1}
_EN_UNIT_DAYS = {"week": 7, "weeks": 7, "wk": 7, "wks": 7, "day": 1, "days": 1}
_KO_UNIT_MONTHS = {"년": 12, "개월": 1, "달": 1}
_KO_UNIT_DAYS = {"주": 7, "일": 1}


def find_durations(text: str) -> list[dict]:
    """Warranty durations such as ``2yr``, ``12 months``, ``2년``, ``12개월``.

    Korean date fragments like ``2026년 12월 18일`` are filtered out so they are
    never mistaken for durations.
    """
    if not text:
        return []
    found: list[dict] = []
    for m in _RE_DUR_EN.finditer(text):
        try:
            n = int(m.group(1))
        except ValueError:
            continue
        unit = m.group(2).lower()
        months = _EN_UNIT_MONTHS.get(unit)
        days = _EN_UNIT_DAYS.get(unit)
        if months:
            found.append({"start": m.start(), "months": n * months, "days": None, "raw": m.group(0).strip()})
        elif days:
            found.append({"start": m.start(), "months": None, "days": n * days, "raw": m.group(0).strip()})
    for m in _RE_DUR_KO.finditer(text):
        try:
            n = int(m.group(1))
        except ValueError:
            continue
        unit = m.group(2)
        raw = m.group(0).strip()
        if unit == "년" and (len(m.group(1)) == 4 or re.match(r"\s*\d{1,2}\s*월", text[m.end(): m.end() + 8])):
            continue  # part of a date like 2026년 12월
        if unit == "일" and re.search(r"\d{1,2}\s*월\s*$", text[max(0, m.start() - 8): m.start()]):
            continue  # day of a Korean date like 12월 18일
        months = _KO_UNIT_MONTHS.get(unit)
        days = _KO_UNIT_DAYS.get(unit)
        if months:
            found.append({"start": m.start(), "months": n * months, "days": None, "raw": raw})
        elif days:
            found.append({"start": m.start(), "months": None, "days": n * days, "raw": raw})
    found.sort(key=lambda x: x["start"])
    return found


def find_duration(text: str) -> dict | None:
    """First plausible warranty duration in ``text``."""
    ds = find_durations(text)
    return ds[0] if ds else None


def _find_purchase_date(text: str, name_flat: str, exclude: date | None = None) -> date | None:
    if text:
        for line in text.splitlines():
            if _PURCHASE_LINE_RE.search(line):
                for dt in find_dates(line):
                    return dt["date"]
    for dt in find_dates(text or ""):
        if exclude is None or dt["date"] != exclude:
            return dt["date"]
    for dt in find_dates(name_flat or ""):
        if exclude is None or dt["date"] != exclude:
            return dt["date"]
    return None


def extract_warranty(text: str, name: str = "") -> dict:
    """Extract warranty expiry from ``text`` (+ filename context).

    Returns ``{"expiry": date|None, "source": "explicit"|"duration"|None,
    "purchase_date": date|None, "duration": {...}|None}``.
    """
    text = text or ""
    name_flat = (name or "").replace("_", " ")
    full = name_flat + ("\n" + text if text else "")

    expiry: date | None = None
    source: str | None = None

    # 1) date immediately followed by 까지 / until  (e.g. "2027-01-09까지")
    for dt in find_dates(full):
        tail = full[dt["end"]: dt["end"] + 16]
        if re.match(r"(?i)^\s*(?:까지|until)", tail):
            expiry, source = dt["date"], "explicit"
            break

    # 2) expiry keyword followed by a date on the same line
    if expiry is None:
        for m in _EXPIRY_KW_RE.finditer(full):
            seg = full[m.end(): m.end() + 56].split("\n", 1)[0]
            ds = find_dates(seg)
            if ds:
                expiry, source = ds[0]["date"], "explicit"
                break

    purchase = _find_purchase_date(text, name_flat, exclude=expiry)
    duration = find_duration(full)

    # 3) purchase date + warranty duration
    if expiry is None and duration is not None and purchase is not None and _WARRANTY_KW_RE.search(full):
        if duration.get("months"):
            expiry = add_months(purchase, int(duration["months"]))
        elif duration.get("days"):
            expiry = purchase + timedelta(days=int(duration["days"]))
        source = "duration"

    return {"expiry": expiry, "source": source, "purchase_date": purchase, "duration": duration}


# ---------------------------------------------------------------------------
# Classification keywords
# ---------------------------------------------------------------------------
_RECEIPT_WORD_RE = re.compile(
    r"(?i)(receipt|invoice|영수증|거래\s*명세|세금\s*계산서|order\s+confirmation|주문서|결제\s*내역)"
)
_MANUAL_WORD_RE = re.compile(
    r"(?i)(manual|guide|handbook|user\s+guide|사용\s*설명서|사용설명서|매뉴얼|설명서|설치\s*가이드|사용법|quick\s*start)"
)


def classify_text(name: str, text: str, amount: dict | None, warranty: dict) -> tuple[str, int]:
    """Return ``(category, score)`` for a non-duplicate, non-oversized item."""
    name_flat = (name or "").replace("_", " ")
    text = text or ""
    s_w = 2 * len(_WARRANTY_KW_RE.findall(name_flat)) + len(_WARRANTY_KW_RE.findall(text))
    if warranty.get("expiry"):
        s_w += 2
    if warranty.get("duration") and _WARRANTY_KW_RE.search(name_flat + "\n" + text):
        s_w += 1

    s_r = 2 * len(_RECEIPT_WORD_RE.findall(name_flat)) + len(_RECEIPT_WORD_RE.findall(text))
    if amount:
        s_r += 2
    if re.search(r"(?i)\breceipt\b", text):
        s_r += 1

    s_m = 2 * len(_MANUAL_WORD_RE.findall(name_flat)) + len(_MANUAL_WORD_RE.findall(text))

    best = "Review"
    best_score = 0
    # Tie-break priority: Warranties > Receipts > Manuals
    for cat, score in (("Warranties", s_w), ("Receipts", s_r), ("Manuals", s_m)):
        if score > best_score:
            best, best_score = cat, score
    return best, best_score


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------
_COPY_SUFFIX_RE = re.compile(
    r"(?i)(?:\s*\(\d+\)|\s*[-_ ]?\s*copy(?:\s*\d+)?|\s*[-_ ]?\s*복사본?\s*\d*|\s*[-_ ]?\s*사본\s*\d*|\s*[-_ ]?\s*\(\d+\))\s*$"
)
_COPY_MARKER_RE = re.compile(r"(?i)(\(\d+\)|\bcopy\b|복사본?|사본)")


def normalize_stem(name: str) -> str:
    """Lower-cased, copy-marker-free, punctuation-free filename stem."""
    s = unicodedata.normalize("NFKC", name or "")
    s = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", s)
    prev = None
    while prev != s:
        prev = s
        s = _COPY_SUFFIX_RE.sub("", s).strip()
    s = s.lower()
    s = re.sub(r"[^0-9a-z가-힣]", "", s)
    return s


def _has_copy_marker(name: str) -> bool:
    return bool(_COPY_MARKER_RE.search(name or ""))


def _duplicate_groups(items: list[dict]) -> list[list[int]]:
    """Group indices that share a sha1 *or* (normalized stem + size)."""
    n = len(items)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    buckets: dict[tuple, int] = {}
    for i, it in enumerate(items):
        keys: list[tuple] = []
        sha = (it.get("sha1") or "").strip().lower()
        if sha:
            keys.append(("sha1", sha))
        stem = normalize_stem(it.get("name", ""))
        size = int(it.get("size") or 0)
        if stem and size > 0:
            keys.append(("stem", stem, size))
        for key in keys:
            if key in buckets:
                union(buckets[key], i)
            else:
                buckets[key] = i

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return [g for g in groups.values() if len(g) > 1]


# ---------------------------------------------------------------------------
# Item classification
# ---------------------------------------------------------------------------
def _normalize_item(item: dict, as_of: date) -> dict:
    name = str(item.get("name") or "untitled")
    text = item.get("text")
    if text is None:
        text = item.get("snippet") or ""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text[: MAX_TEXT_CHARS * 4]).decode("utf-8", "replace")
    text = str(text)[:MAX_TEXT_CHARS]
    try:
        size = int(item.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size <= 0 and text:
        size = len(text.encode("utf-8", "replace"))
    ext_match = re.search(r"(\.[A-Za-z0-9]{1,6})$", name)
    ext = ext_match.group(1).lower() if ext_match else ""
    sha1 = str(item.get("sha1") or "").strip().lower()
    if not sha1:
        if text:
            sha1 = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
        else:
            sha1 = hashlib.sha1(f"goblin-item:{item.get('id')}:{name}:{size}".encode("utf-8")).hexdigest()
    preview = re.sub(r"\s+", " ", text).strip()[:180]
    return {
        "id": str(item.get("id") if item.get("id") is not None else f"item-{name}"),
        "name": name,
        "size": size,
        "size_human": human_bytes(size),
        "mime": item.get("mime") or item.get("content_type") or None,
        "created_at": item.get("created_at") or None,
        "modified_at": item.get("modified_at") or None,
        "sha1": sha1,
        "ext": ext,
        "source": item.get("source") or "demo",
        "preview": preview,
        "_text": text,
        "_as_of": as_of,
    }


def _modified_date(item: dict, fallback: date) -> date:
    raw = item.get("modified_at") or item.get("created_at") or ""
    d = parse_date(str(raw)[:10]) if raw else None
    return d or fallback


def _classify_item(it: dict, as_of: date) -> dict:
    name = it["name"]
    text = it.pop("_text", "") or ""
    as_of = it.pop("_as_of", as_of)
    size = it["size"]

    amount = parse_amount(text)
    amount_in_name = parse_amount(name.replace("_", " "))
    if amount is None and amount_in_name:
        amount = amount_in_name
    warranty = extract_warranty(text, name)

    date_val: date | None = None
    if text:
        for line in text.splitlines():
            if _PURCHASE_LINE_RE.search(line) or _RECEIPT_WORD_RE.search(line):
                ds = find_dates(line)
                if ds:
                    date_val = ds[0]["date"]
                    break
        if date_val is None:
            # First date in body that is not the warranty expiry
            for dt in find_dates(text):
                if warranty.get("expiry") and dt["date"] == warranty["expiry"]:
                    continue
                date_val = dt["date"]
                break
    if date_val is None and warranty.get("purchase_date"):
        date_val = warranty["purchase_date"]

    category, _score = classify_text(name, text, amount, warranty)

    is_oversized = size > OVERSIZED_BYTES
    review_reason: str | None = None
    needs_review = False
    status = "ok"
    days_left: int | None = None
    expiry: date | None = warranty.get("expiry")
    proposed_folder = FOLDER_REVIEW
    year: int | None = None

    if is_oversized:
        category = "Review"
        status = "oversized"
        review_reason = "oversized"
        needs_review = True
        proposed_folder = FOLDER_REVIEW
    elif category == "Warranties":
        if date_val is None:
            date_val = None
        ref_year = warranty.get("purchase_date") or date_val or expiry or _modified_date(it, as_of)
        year = ref_year.year
        proposed_folder = f"{FOLDER_ROOT}/{year}/Warranties"
        if expiry is not None:
            days_left = (expiry - as_of).days
            if days_left < 0:
                status = "expired"
            elif days_left <= EXPIRING_SOON_DAYS:
                status = "expiring_soon"
            else:
                status = "ok"
        else:
            status = "ok"
            needs_review = True
            review_reason = "no_expiry"
    elif category == "Receipts":
        ref_year = date_val or _modified_date(it, as_of)
        year = ref_year.year
        proposed_folder = f"{FOLDER_ROOT}/{year}/Receipts"
    elif category == "Manuals":
        proposed_folder = FOLDER_MANUALS
    else:
        category = "Review"
        status = "ok"
        review_reason = "unrecognized"
        needs_review = True
        proposed_folder = FOLDER_REVIEW

    merchant = extract_merchant(text, name if category in ("Receipts", "Warranties", "Manuals") else "")
    title = extract_title(text, name if category in ("Receipts", "Warranties", "Manuals") else "")

    it.update(
        {
            "category": category,
            "year": year,
            "merchant": merchant,
            "title": title,
            "amount": amount["amount"] if amount else None,
            "currency": amount["currency"] if amount else None,
            "date": date_val.isoformat() if date_val else None,
            "warranty_expiry": expiry.isoformat() if expiry else None,
            "warranty_source": warranty.get("source"),
            "warranty_duration": (warranty.get("duration") or {}).get("raw") if warranty.get("duration") else None,
            "days_left": days_left,
            "status": status,
            "is_duplicate_of": None,
            "duplicate_of_name": None,
            "review_reason": review_reason,
            "needs_review": needs_review,
            "proposed_folder": proposed_folder,
        }
    )
    return it


_CATEGORY_ORDER = {c: i for i, c in enumerate(CATEGORIES)}


def _sort_key(it: dict):
    cat = it["category"]
    sub = 0
    if cat == "Warranties":
        dl = it.get("days_left")
        sub = (0, dl) if dl is not None else (1, 0)
    elif cat == "Receipts":
        d = it.get("date") or ""
        sub = -int(d.replace("-", "")) if d.replace("-", "").isdigit() else 99999999
    elif cat == "Review":
        sub = 0 if it["status"] == "oversized" else 1
    return (_CATEGORY_ORDER.get(cat, 99), sub if isinstance(sub, tuple) else (0, sub), it["name"].lower())


def analyze(items: list[dict], as_of: date | None = None) -> dict:
    """Full deterministic pipeline: normalize → classify → dedupe → summarize."""
    as_of = as_of or date.today()
    base = [_classify_item(_normalize_item(item, as_of), as_of) for item in items]

    # --- duplicate pass: override the extra copies -------------------------
    for group in _duplicate_groups(base):
        ordered = sorted(
            group,
            key=lambda i: (
                _has_copy_marker(base[i]["name"]),
                base[i].get("modified_at") or "",
                base[i]["name"].lower(),
                base[i]["id"],
            ),
        )
        original_idx = ordered[0]
        original = base[original_idx]
        for idx in ordered[1:]:
            dup = base[idx]
            dup["is_duplicate_of"] = original["id"]
            dup["duplicate_of_name"] = original["name"]
            dup["category"] = "Duplicates"
            dup["status"] = "duplicate"
            dup["review_reason"] = None
            dup["needs_review"] = False
            dup["proposed_folder"] = FOLDER_REVIEW

    base.sort(key=_sort_key)

    counts = {c: 0 for c in CATEGORIES}
    status_counts = {s: 0 for s in STATUSES}
    spend: dict[str, float] = {}
    spend_by_category: dict[str, dict[str, float]] = {}
    bytes_reclaimable = 0
    folders: set[str] = set()
    watchlist: list[dict] = []

    for it in base:
        counts[it["category"]] += 1
        status_counts[it["status"]] = status_counts.get(it["status"], 0) + 1
        folders.add(it["proposed_folder"])
        if it["status"] in ("duplicate", "oversized"):
            bytes_reclaimable += int(it["size"] or 0)
        if it["status"] not in ("duplicate", "oversized") and it.get("amount") is not None and it.get("currency"):
            cur = it["currency"]
            amt = float(it["amount"])
            spend[cur] = round(spend.get(cur, 0.0) + amt, 2)
            bucket = spend_by_category.setdefault(it["category"], {})
            bucket[cur] = round(bucket.get(cur, 0.0) + amt, 2)
        if it["category"] == "Warranties" and it.get("warranty_expiry"):
            watchlist.append(
                {
                    "id": it["id"],
                    "name": it["name"],
                    "merchant": it.get("merchant"),
                    "warranty_expiry": it["warranty_expiry"],
                    "days_left": it["days_left"],
                    "status": it["status"],
                }
            )
    for cur in spend:
        if float(spend[cur]).is_integer():
            spend[cur] = int(spend[cur])
    for bucket in spend_by_category.values():
        for cur, val in list(bucket.items()):
            if float(val).is_integer():
                bucket[cur] = int(val)

    watchlist.sort(key=lambda w: (w["days_left"] if w["days_left"] is not None else 10**6, w["name"]))

    ordered_folders = sorted(
        folders,
        key=lambda p: (0 if re.search(r"/\d{4}/", p) else 1, p.count("/"), p),
    )
    summary = {
        "as_of": as_of.isoformat(),
        "total_items": len(base),
        "counts": counts,
        "status_counts": status_counts,
        "spend": spend,
        "spend_by_category": spend_by_category,
        "expiring_soon": status_counts.get("expiring_soon", 0),
        "expired": status_counts.get("expired", 0),
        "duplicates": status_counts.get("duplicate", 0),
        "oversized": status_counts.get("oversized", 0),
        "bytes_reclaimable": bytes_reclaimable,
        "bytes_reclaimable_human": human_bytes(bytes_reclaimable),
        "proposed_folders": ordered_folders,
        "warranty_watchlist": watchlist,
    }

    return {"as_of": as_of.isoformat(), "items": base, "summary": summary}


def folder_prefixes(paths: list[str]) -> list[str]:
    """All nested folder paths needed to create ``paths`` (parents first)."""
    out: set[str] = set()
    for p in paths:
        parts = [x for x in p.split("/") if x]
        for i in range(1, len(parts) + 1):
            out.add("/".join(parts[:i]))
    return sorted(out, key=lambda p: (p.count("/"), 0 if re.search(r"/\d{4}(/|$)", p) else 1, p))


# ---------------------------------------------------------------------------
# Report rendering
# ---------------------------------------------------------------------------
def _md_cell(value: object) -> str:
    if value is None:
        return "—"
    s = str(value).replace("|", "\\|").replace("\n", " ")
    return s if s.strip() else "—"


def _fmt_amount(amount: object, currency: object) -> str:
    if amount is None or not currency:
        return "—"
    try:
        if currency == "KRW":
            return f"₩{int(round(float(amount))):,}"
        if currency == "USD":
            return f"${float(amount):,.2f}"
    except (TypeError, ValueError):
        pass
    return f"{currency} {amount}"


def fmt_spend(spend: dict) -> str:
    if not spend:
        return "—"
    parts = [_fmt_amount(v, k) for k, v in spend.items()]
    return " · ".join(parts)


def render_tree(paths: list[str]) -> str:
    """Render folder paths as an ASCII tree."""
    tree: dict = {}
    for p in paths:
        node = tree
        for part in [x for x in p.split("/") if x]:
            node = node.setdefault(part, {})
    lines: list[str] = []

    def walk(node: dict, prefix: str) -> None:
        keys = list(node.keys())
        for i, key in enumerate(keys):
            last = i == len(keys) - 1
            lines.append(prefix + ("└── " if last else "├── ") + key)
            walk(node[key], prefix + ("    " if last else "│   "))

    walk(tree, "")
    return "\n".join(lines) if lines else "(none)"


_STATUS_LABEL = {
    "expiring_soon": "🟠 EXPIRING SOON",
    "expired": "🔴 EXPIRED",
    "ok": "🟢 OK",
    "duplicate": "👯 DUPLICATE",
    "oversized": "🐘 OVERSIZED",
}


def render_markdown(result: dict, meta: dict | None = None) -> str:
    """Clean bilingual (EN/KR) Markdown dossier."""
    meta = meta or {}
    items = result["items"]
    s = result["summary"]
    as_of = result.get("as_of") or s.get("as_of")
    mode = meta.get("mode", "demo")
    source = meta.get("source", "demo")
    generated_at = meta.get("generated_at") or ""
    folder_id = meta.get("folder_id")
    connector_how = meta.get("connector_how")
    token_found = int(meta.get("env_token_keys_found", 0) or 0)

    lines: list[str] = []
    a = lines.append
    a("# 🧾 Box Goblin Dossier — 영수증·보증서 대청소 보고서")
    a("")
    a(f"> **Mode / 모드:** `{mode}` · **Source / 출처:** `{source}`" + (f" (folder `{folder_id}`)" if folder_id else ""))
    a(f"> **Generated / 생성:** {generated_at or '—'} · **As of / 기준일:** {as_of}")
    a(
        f"> **Connector / 커넥터:** `box` (via Sprites gateway"
        + (f", discovery: `{connector_how}`" if connector_how else "")
        + f") · **Token in Sprite / 스프라이트 내 토큰:** none — {token_found} secret key(s) found"
    )
    a("")
    a("## 📊 Summary · 요약")
    a("")
    a("| Metric / 지표 | Value / 값 |")
    a("| --- | --- |")
    a(f"| Files scanned / 스캔한 파일 | {s['total_items']} |")
    a(f"| Total spend / 총 지출 | {fmt_spend(s['spend'])} |")
    a(f"| Expiring soon (≤ {EXPIRING_SOON_DAYS} days) / 만료 임박 | {s['expiring_soon']} |")
    a(f"| Expired / 만료됨 | {s['expired']} |")
    a(f"| Duplicates / 중복 | {s['duplicates']} |")
    a(f"| Oversized (≥ 50 MiB) / 대용량 | {s['oversized']} |")
    a(f"| Reclaimable / 정리 가능 용량 | {s['bytes_reclaimable_human']} |")
    a(f"| Proposed folders / 제안 폴더 | {len(s['proposed_folders'])} |")
    a("")
    counts = s["counts"]
    a(
        "**Categories / 분류:** "
        + " · ".join(f"{c} {counts.get(c, 0)}" for c in CATEGORIES)
    )
    a("")

    # --- Warranty watchlist ---
    a("## ⏳ Warranty Watchlist · 보증 만료 감시")
    a("")
    watch = s.get("warranty_watchlist") or []
    if watch:
        a("| Status / 상태 | Item / 품목 | Merchant / 판매처 | Expires / 만료일 | Days left / 남은 일 |")
        a("| --- | --- | --- | --- | --- |")
        for w in watch:
            dl = w.get("days_left")
            a(
                f"| {_STATUS_LABEL.get(w['status'], w['status'])} | {_md_cell(w['name'])} | {_md_cell(w.get('merchant'))} "
                f"| {_md_cell(w.get('warranty_expiry'))} | {dl if dl is not None else '—'} |"
            )
    else:
        a("_No warranties with an expiry date were found. / 만료일이 있는 보증서가 없습니다._")
    a("")

    # --- Receipts ---
    receipts = [i for i in items if i["category"] == "Receipts"]
    a("## 🧾 Receipts · 영수증")
    a("")
    if receipts:
        a("| Date / 날짜 | Merchant / 판매처 | Amount / 금액 | File / 파일 | Destination / 대상 폴더 |")
        a("| --- | --- | --- | --- | --- |")
        for i in receipts:
            a(
                f"| {_md_cell(i.get('date'))} | {_md_cell(i.get('merchant')) or _md_cell(i.get('title'))} "
                f"| {_fmt_amount(i.get('amount'), i.get('currency'))} | {_md_cell(i['name'])} | `{i['proposed_folder']}` |"
            )
    else:
        a("_No receipts found. / 영수증이 없습니다._")
    a("")

    # --- Warranties ---
    warranties = [i for i in items if i["category"] == "Warranties"]
    a("## 🛡️ Warranties · 보증서")
    a("")
    if warranties:
        a("| Purchase / 구매일 | Expires / 만료일 | Status / 상태 | Merchant / 판매처 | File / 파일 | Destination / 대상 폴더 |")
        a("| --- | --- | --- | --- | --- | --- |")
        for i in warranties:
            st = _STATUS_LABEL.get(i["status"], i["status"])
            dl = i.get("days_left")
            if dl is not None:
                st += f" ({dl:+d}d)"
            a(
                f"| {_md_cell(i.get('date'))} | {_md_cell(i.get('warranty_expiry'))} | {st} | {_md_cell(i.get('merchant'))} "
                f"| {_md_cell(i['name'])} | `{i['proposed_folder']}` |"
            )
    else:
        a("_No warranties found. / 보증서가 없습니다._")
    a("")

    # --- Manuals ---
    manuals = [i for i in items if i["category"] == "Manuals"]
    a("## 📚 Manuals · 설명서")
    a("")
    if manuals:
        a("| File / 파일 | Size / 크기 | Destination / 대상 폴더 |")
        a("| --- | --- | --- |")
        for i in manuals:
            a(f"| {_md_cell(i['name'])} | {i['size_human']} | `{i['proposed_folder']}` |")
    else:
        a("_No manuals found. / 설명서가 없습니다._")
    a("")

    # --- Duplicates ---
    dups = [i for i in items if i["category"] == "Duplicates"]
    a("## 👯 Duplicates · 중복 파일")
    a("")
    if dups:
        a("| File / 파일 | Duplicate of / 원본 | Size / 크기 | Destination / 대상 폴더 |")
        a("| --- | --- | --- | --- |")
        for i in dups:
            a(f"| {_md_cell(i['name'])} | {_md_cell(i.get('duplicate_of_name'))} | {i['size_human']} | `{i['proposed_folder']}` |")
    else:
        a("_No duplicates found. / 중복 파일이 없습니다._")
    a("")

    # --- Review ---
    review = [i for i in items if i["category"] == "Review"]
    a("## 🗄️ Review · 직접 확인 필요")
    a("")
    if review:
        reason_label = {"oversized": "Oversized ≥ 50 MiB / 대용량", "unrecognized": "Unrecognized / 분류 불가", "no_expiry": "No expiry date / 만료일 없음"}
        a("| File / 파일 | Size / 크기 | Reason / 사유 | Destination / 대상 폴더 |")
        a("| --- | --- | --- | --- |")
        for i in review:
            reason = reason_label.get(i.get("review_reason") or "", i.get("review_reason") or "—")
            a(f"| {_md_cell(i['name'])} | {i['size_human']} | {reason} | `{i['proposed_folder']}` |")
    else:
        a("_Nothing needs human review. / 직접 확인할 파일이 없습니다._")
    a("")

    # --- Folder tree ---
    a("## 📁 Proposed Folder Tree · 정리 대상 폴더")
    a("")
    a("```text")
    a(render_tree(s["proposed_folders"]))
    a("```")
    a("")

    # --- Guardrail ---
    g = meta.get("guardrail")
    a("## 😈 Delete Guardrail Proof · 삭제 차단 증명")
    a("")
    if g:
        target = g.get("target") or {}
        resp = g.get("response") or {}
        req = g.get("request") or {}
        a(f"- **Attempted / 시도:** `{req.get('method', 'DELETE')} {req.get('path', '')}` → `{target.get('name', target.get('id', '—'))}`")
        a(f"- **Authorization header / 인증 헤더:** {'none — 0 tokens on the Sprite / 없음 — 스프라이트 토큰 0' if not req.get('authorization_header_sent', False) else 'present'}")
        a(f"- **Gateway response / 게이트웨이 응답:** `{resp.get('status')} {resp.get('status_text', '')}` — {'BLOCKED / 차단됨' if g.get('gateway_blocked') else 'NOT BLOCKED / 차단되지 않음'}")
        a(f"- **File still exists / 파일 잔존:** {'yes / 예' if g.get('file_still_exists') else ('no / 아니오' if g.get('file_still_exists') is False else 'unverified / 미확인')}")
        if g.get("simulated"):
            a("- **Note / 참고:** Simulated gateway response (demo mode) / 데모 모드의 시뮬레이션 응답")
        if g.get("warning"):
            a(f"- **Warning / 경고:** {g['warning']}")
    else:
        a("_Not run yet — call `POST /api/test-delete-guardrail` to send a real `DELETE /2.0/files/{id}` through the gateway. / 아직 실행 전 — `POST /api/test-delete-guardrail`을 호출하면 게이트웨이로 실제 DELETE 요청을 보낸다._")
    a("")
    a("---")
    a("*The Goblin tidies, tags and reports — it never deletes or moves your files. DELETE, sharing changes and account admin calls are blocked at the Sprites Box Connector gateway. / 도깨비는 정리·분류·보고만 하고 파일을 삭제하거나 옮기지 않습니다. 삭제·공유 변경·계정 관리는 Sprites Box 커넥터 게이트웨이에서 차단됩니다.*")
    a("")
    return "\n".join(lines)


def build_ledger(result: dict, meta: dict | None = None) -> dict:
    """Structured JSON ledger for ``goblin_ledger.json``."""
    meta = meta or {}
    s = result["summary"]
    return {
        "generator": GENERATOR,
        "version": VERSION,
        "generated_at": meta.get("generated_at"),
        "mode": meta.get("mode", "demo"),
        "source": meta.get("source", "demo"),
        "connector": "box",
        "connector_how": meta.get("connector_how"),
        "folder_id": meta.get("folder_id"),
        "as_of": result.get("as_of"),
        "token_in_sprite": False,
        "env_token_keys_found": int(meta.get("env_token_keys_found", 0) or 0),
        "summary": s,
        "folder_tree": render_tree(s["proposed_folders"]),
        "items": result["items"],
        "guardrail": meta.get("guardrail"),
        "safety": {
            "deletes_files": False,
            "moves_files": False,
            "delete_blocked_at_gateway": True,
            "note": "The Goblin only proposes folders and uploads reports. DELETE is never forwarded by the Sprites Box Connector gateway.",
        },
    }


# ---------------------------------------------------------------------------
# Demo dataset — a realistic messy inbox, dates relative to ``as_of``
# ---------------------------------------------------------------------------
def _iso_ts(day: date, hour: int = 9, minute: int = 15) -> str:
    return f"{day.isoformat()}T{hour:02d}:{minute:02d}:00Z"


def _ko_date(day: date) -> str:
    return f"{day.year}년 {day.month}월 {day.day}일"


def build_demo_inbox(as_of: date | None = None) -> list[dict]:
    """15-item messy sample inbox (receipts, warranties, manuals, dupes, review)."""
    as_of = as_of or date.today()

    def d(off: int) -> date:
        return as_of + timedelta(days=off)

    def text_item(id_: str, name: str, text: str, mod_day: date, hour: int = 9, mime: str = "text/plain"):
        raw = text.encode("utf-8")
        return {
            "id": id_,
            "name": name,
            "size": len(raw),
            "mime": mime,
            "created_at": _iso_ts(mod_day, hour, 5),
            "modified_at": _iso_ts(mod_day, hour, 15),
            "sha1": hashlib.sha1(raw).hexdigest(),
            "text": text,
            "source": "demo",
        }

    def binary_item(id_: str, name: str, size: int, mod_day: date, mime: str):
        return {
            "id": id_,
            "name": name,
            "size": size,
            "mime": mime,
            "created_at": _iso_ts(mod_day, 14, 2),
            "modified_at": _iso_ts(mod_day, 14, 40),
            "sha1": hashlib.sha1(f"demo-binary:{id_}:{name}:{size}".encode("utf-8")).hexdigest(),
            "text": "",
            "source": "demo",
        }

    items: list[dict] = []

    # --- Receipts (5) -------------------------------------------------------
    coupang_day = d(-10)
    items.append(
        text_item(
            "demo-001",
            f"receipt_coupang_{coupang_day.isoformat()}.txt",
            "영수증 / RECEIPT\n"
            "상호: 쿠팡 (Coupang)\n"
            "상품: 무선충전기 15W\n"
            f"결제일: {_ko_date(coupang_day)}\n"
            "결제 금액: ₩84,200\n",
            coupang_day,
        )
    )

    starbucks_day = d(-3)
    starbucks_text = (
        "RECEIPT\n"
        "Merchant: 스타벅스 (Starbucks)\n"
        "Item: 아이스 아메리카노 Venti\n"
        f"Date: {starbucks_day.isoformat()}\n"
        "Total: ₩12,600\n"
    )
    items.append(text_item("demo-002", f"receipt_starbucks_{starbucks_day.isoformat()}.txt", starbucks_text, starbucks_day))

    emart_day = d(-21)
    emart_text = (
        "{\n"
        '  "receipt": true,\n'
        '  "merchant": "이마트 (emart)",\n'
        '  "product": "주방용품 외 3건",\n'
        f'  "date": "{emart_day.isoformat()}",\n'
        '  "total": "₩156,400",\n'
        '  "currency": "KRW"\n'
        "}\n"
    )
    items.append(text_item("demo-003", f"receipt_emart_{emart_day.isoformat()}.json", emart_text, emart_day, mime="application/json"))

    amazon_day = d(-34)
    items.append(
        text_item(
            "demo-004",
            f"receipt_amazon_{amazon_day.isoformat()}.txt",
            "ORDER RECEIPT\n"
            "Merchant: Amazon.com\n"
            "Product: USB-C Hub 7-in-1\n"
            f"Order date: {amazon_day.month:02d}/{amazon_day.day:02d}/{amazon_day.year}\n"
            "Total: $129.99\n",
            amazon_day,
        )
    )

    baemin_day = d(-6)
    items.append(
        text_item(
            "demo-005",
            f"receipt_baemin_{baemin_day.isoformat()}.txt",
            "영수증\n"
            "상호: 배달의민족 (Baemin)\n"
            "품목: 치킨 + 콜라 1.25L\n"
            f"주문일: {baemin_day.isoformat()}\n"
            "결제금액: ₩28,500\n",
            baemin_day,
        )
    )

    # --- Warranties (4) -----------------------------------------------------
    tv_expiry = d(12)
    tv_purchase = d(12 - 365)
    items.append(
        text_item(
            "demo-006",
            f"warranty_samsung_tv_expires_{tv_expiry.isoformat()}.md",
            "# 품질보증서 · Warranty Card\n\n"
            "Merchant: 삼성전자 (Samsung)\n"
            'Product: Neo QLED 55" TV (KQ55)\n'
            f"구매일: {tv_purchase.isoformat()}\n"
            f"보증 만료일: {tv_expiry.isoformat()}\n"
            "보증기간: 1년\n",
            tv_purchase,
            mime="text/markdown",
        )
    )

    lg_expiry = d(-40)
    lg_purchase = d(-400)
    items.append(
        text_item(
            "demo-007",
            "warranty_lg_aircon_expired.txt",
            "품질보증서 (Warranty Card)\n\n"
            "상호: LG전자 (LG Electronics)\n"
            "제품: 휘센 벽걸이 에어컨 10평\n"
            f"구매일: {lg_purchase.isoformat()}\n"
            "보증 기간: 1년\n"
            f"만료일: {lg_expiry.isoformat()}\n",
            lg_purchase,
        )
    )

    apple_purchase = d(-140)
    items.append(
        text_item(
            "demo-008",
            f"warranty_apple_macbook_{apple_purchase.isoformat()}.txt",
            "WARRANTY CERTIFICATE\n\n"
            "Merchant: Apple\n"
            'Product: MacBook Air M4 13"\n'
            f"Purchase date: {apple_purchase.isoformat()}\n"
            "Warranty: 24 months\n",
            apple_purchase,
        )
    )

    dyson_expiry = d(25)
    dyson_purchase = add_months(dyson_expiry, -12)
    items.append(
        text_item(
            "demo-009",
            "warranty_dyson_vacuum_12months.txt",
            "WARRANTY CARD\n\n"
            "Merchant: Dyson\n"
            "Product: V11 무선청소기\n"
            f"구매일: {dyson_purchase.isoformat()}\n"
            "보증기간: 12개월\n",
            dyson_purchase,
        )
    )

    # --- Manuals (2) --------------------------------------------------------
    items.append(
        text_item(
            "demo-010",
            "manual_samsung_tv_55.md",
            '# Neo QLED 55" TV — 사용설명서 / User Manual\n\n'
            "- 전원 연결 및 초기 채널 설정\n"
            "- 리모컨 페어링: 전원 버튼을 3초간 길게 누르기\n"
            "- 문제 해결: 화면이 깜빡이면 HDMI 케이블 점검\n",
            d(-350),
            mime="text/markdown",
        )
    )
    items.append(
        text_item(
            "demo-011",
            "manual_lg_aircon_install.txt",
            "LG 휘센 에어컨 설치 가이드 (Quick Start Guide)\n\n"
            "1. 실외기 배관 연결 상태 확인\n"
            "2. 실내기 수평 확인\n"
            "3. 리모컨 배터리 삽입\n",
            d(-390),
        )
    )

    # --- Duplicates (2) -----------------------------------------------------
    items.append(
        text_item(
            "demo-012",
            f"receipt_emart_{emart_day.isoformat()} (1).json",
            emart_text,
            emart_day,
            hour=10,
            mime="application/json",
        )
    )
    items.append(
        text_item(
            "demo-013",
            f"receipt_starbucks_{starbucks_day.isoformat()}_copy.txt",
            starbucks_text,
            starbucks_day,
            hour=11,
        )
    )

    # --- Review (2) ---------------------------------------------------------
    shot_day = d(-2)
    items.append(
        binary_item(
            "demo-014",
            f"IMG_{shot_day.strftime('%Y%m%d')}_0042.png",
            2_516_582,
            shot_day,
            "image/png",
        )
    )
    items.append(
        binary_item(
            "demo-015",
            "family_trip_video_final.zip",
            431_882_240,
            d(-45),
            "application/zip",
        )
    )

    return items


if __name__ == "__main__":  # pragma: no cover - tiny manual preview
    import json

    res = analyze(build_demo_inbox())
    print(json.dumps(res["summary"], ensure_ascii=False, indent=2))
