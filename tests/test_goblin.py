"""Unit tests for goblin.py — deterministic parsing, duplicates, expiry, reports.

Run from the project root:  python3 -m unittest -v
"""

from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import goblin  # noqa: E402

AS_OF = date(2026, 12, 28)


def _item(id_, name, text="", size=None, sha1=None, modified_at=None):
    return {
        "id": id_,
        "name": name,
        "text": text,
        "size": len(text.encode("utf-8")) if size is None else size,
        "sha1": sha1,
        "modified_at": modified_at,
    }


class DateParsingTests(unittest.TestCase):
    def test_iso_date(self):
        self.assertEqual(goblin.parse_date("Date: 2026-12-25"), date(2026, 12, 25))

    def test_dot_and_slash_forms(self):
        self.assertEqual(goblin.parse_date("2026.02.03 결제"), date(2026, 2, 3))
        self.assertEqual(goblin.parse_date("2026/7/4"), date(2026, 7, 4))

    def test_korean_date(self):
        self.assertEqual(goblin.parse_date("결제일: 2026년 12월 18일"), date(2026, 12, 18))
        self.assertEqual(goblin.parse_date("2026년 1월 9일"), date(2026, 1, 9))

    def test_us_date(self):
        self.assertEqual(goblin.parse_date("Order date: 11/24/2026"), date(2026, 11, 24))

    def test_invalid_dates_are_ignored(self):
        self.assertIsNone(goblin.parse_date("2026-02-30"))
        self.assertIsNone(goblin.parse_date("13/40/2026"))
        self.assertIsNone(goblin.parse_date("no dates here"))
        self.assertIsNone(goblin.parse_date(""))

    def test_find_dates_sorted(self):
        dates = goblin.find_dates("from 2026-01-02 to 2027년 3월 4일")
        self.assertEqual([d["date"] for d in dates], [date(2026, 1, 2), date(2027, 3, 4)])

    def test_money_is_not_a_date(self):
        self.assertIsNone(goblin.parse_date("Total: $129.99"))

    def test_add_months(self):
        self.assertEqual(goblin.add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(goblin.add_months(date(2024, 1, 31), 1), date(2024, 2, 29))
        self.assertEqual(goblin.add_months(date(2026, 1, 22), 12), date(2027, 1, 22))
        self.assertEqual(goblin.add_months(date(2026, 1, 22), -12), date(2025, 1, 22))
        self.assertEqual(goblin.add_months(date(2026, 12, 28), 24), date(2028, 12, 28))


class AmountParsingTests(unittest.TestCase):
    def test_krw_symbol(self):
        a = goblin.parse_amount("결제 금액: ₩84,200")
        self.assertEqual((a["currency"], a["amount"]), ("KRW", 84200))

    def test_krw_won_suffix(self):
        a = goblin.parse_amount("합계 156,400원")
        self.assertEqual((a["currency"], a["amount"]), ("KRW", 156400))

    def test_krw_code(self):
        a = goblin.parse_amount("KRW 15,000")
        self.assertEqual((a["currency"], a["amount"]), ("KRW", 15000))

    def test_usd_symbol_and_code(self):
        self.assertEqual(goblin.parse_amount("Total: $129.99")["amount"], 129.99)
        a = goblin.parse_amount("Paid USD 1,299.50")
        self.assertEqual((a["currency"], a["amount"]), ("USD", 1299.5))

    def test_total_line_wins_over_item_lines(self):
        text = "Item A: ₩10,000\nItem B: ₩5,000\n합계: ₩15,000\n"
        self.assertEqual(goblin.parse_amount(text)["amount"], 15000)

    def test_no_amount(self):
        self.assertIsNone(goblin.parse_amount("just a note without money"))
        self.assertIsNone(goblin.parse_amount(""))

    def test_extract_amounts_dedupes_overlapping_spans(self):
        amounts = goblin.extract_amounts("₩84,200원")
        self.assertEqual(len(amounts), 1)
        self.assertEqual(amounts[0]["amount"], 84200)


class WarrantyParsingTests(unittest.TestCase):
    def test_explicit_korean_expiry(self):
        text = "상호: LG전자\n구매일: 2025-11-23\n보증 기간: 1년\n만료일: 2026-11-18\n"
        w = goblin.extract_warranty(text, "warranty_lg_aircon_expired.txt")
        self.assertEqual(w["expiry"], date(2026, 11, 18))
        self.assertEqual(w["source"], "explicit")
        self.assertEqual(w["purchase_date"], date(2025, 11, 23))

    def test_explicit_english_expiry_from_filename(self):
        text = "Warranty: 1 year\n"
        w = goblin.extract_warranty(text, "warranty_samsung_tv_expires_2027-01-09.md")
        self.assertEqual(w["expiry"], date(2027, 1, 9))
        self.assertEqual(w["source"], "explicit")

    def test_korean_until_suffix(self):
        w = goblin.extract_warranty("보증은 2027-01-09까지 입니다.", "warranty_x.txt")
        self.assertEqual(w["expiry"], date(2027, 1, 9))
        self.assertEqual(w["source"], "explicit")

    def test_duration_years_english(self):
        text = "Purchase date: 2026-08-10\nWarranty: 2 years\n"
        w = goblin.extract_warranty(text, "warranty_apple_macbook.txt")
        self.assertEqual(w["expiry"], date(2028, 8, 10))
        self.assertEqual(w["source"], "duration")

    def test_duration_months_english(self):
        text = "Purchase date: 2026-08-10\nWarranty: 24 months\n"
        w = goblin.extract_warranty(text, "warranty_apple.txt")
        self.assertEqual(w["expiry"], date(2028, 8, 10))

    def test_duration_korean_months(self):
        text = "구매일: 2026-01-22\n보증기간: 12개월\n"
        w = goblin.extract_warranty(text, "warranty_dyson_vacuum.txt")
        self.assertEqual(w["expiry"], date(2027, 1, 22))
        self.assertEqual(w["source"], "duration")

    def test_duration_korean_year(self):
        w = goblin.extract_warranty("구매일: 2026-01-09\n보증기간: 1년", "warranty_tv.txt")
        self.assertEqual(w["expiry"], date(2027, 1, 9))

    def test_duration_two_yr_filename(self):
        w = goblin.extract_warranty("Purchase date: 2026-03-01", "warranty_laptop_2yr.txt")
        self.assertEqual(w["expiry"], date(2028, 3, 1))

    def test_korean_date_is_not_mistaken_for_duration(self):
        text = "구매일: 2026년 12월 18일\n보증기간: 6개월\n"
        w = goblin.extract_warranty(text, "warranty_x.txt")
        self.assertEqual(w["purchase_date"], date(2026, 12, 18))
        self.assertEqual(w["duration"]["months"], 6)
        self.assertEqual(w["expiry"], date(2027, 6, 18))

    def test_date_only_warranty_has_no_duration_expiry(self):
        text = "구매일: 2026년 12월 18일\n보증서"
        w = goblin.extract_warranty(text, "warranty_x.txt")
        self.assertIsNone(w["duration"])
        self.assertIsNone(w["expiry"])

    def test_explicit_expiry_beats_duration(self):
        text = "구매일: 2026-01-09\n보증 만료일: 2027-01-09\n보증기간: 5년\n"
        w = goblin.extract_warranty(text, "warranty_tv.md")
        self.assertEqual(w["expiry"], date(2027, 1, 9))
        self.assertEqual(w["source"], "explicit")

    def test_no_warranty_context_no_expiry(self):
        w = goblin.extract_warranty("Order date: 2026-01-01\nDelivery: 3 days", "notes.txt")
        self.assertIsNone(w["expiry"])

    def test_days_duration(self):
        w = goblin.extract_warranty("Purchase date: 2026-01-01\nWarranty: 90 days", "warranty_x.txt")
        self.assertEqual(w["expiry"], date(2026, 4, 1))


class ClassifyAndDedupTests(unittest.TestCase):
    def test_normalize_stem_strips_copy_markers(self):
        base = goblin.normalize_stem("receipt_emart_2026-12-07.json")
        for variant in (
            "receipt_emart_2026-12-07 (1).json",
            "receipt_emart_2026-12-07_copy.json",
            "receipt_emart_2026-12-07 - Copy.json",
            "receipt_emart_2026-12-07 복사본.json",
        ):
            self.assertEqual(goblin.normalize_stem(variant), base, variant)

    def test_normalize_stem_keeps_different_dates_apart(self):
        self.assertNotEqual(
            goblin.normalize_stem("receipt_coupang_2026-12-18.txt"),
            goblin.normalize_stem("receipt_coupang_2026-12-19.txt"),
        )

    def test_classify_receipt_warranty_manual(self):
        receipt = _item("1", "receipt_coupang_2026-12-18.txt", "영수증\n상호: 쿠팡\n결제 금액: ₩84,200")
        warranty = _item("2", "warranty_tv.md", "# 품질보증서\n보증 만료일: 2027-01-09")
        manual = _item("3", "manual_tv.md", "# 사용설명서 / User Manual\n- 전원 연결")
        res = goblin.analyze([receipt, warranty, manual], AS_OF)
        cats = {i["id"]: i["category"] for i in res["items"]}
        self.assertEqual(cats, {"1": "Receipts", "2": "Warranties", "3": "Manuals"})

    def test_unrecognized_goes_to_review(self):
        res = goblin.analyze([_item("1", "IMG_0001.png", "", size=2000)], AS_OF)
        it = res["items"][0]
        self.assertEqual(it["category"], "Review")
        self.assertEqual(it["status"], "ok")
        self.assertEqual(it["review_reason"], "unrecognized")
        self.assertTrue(it["needs_review"])
        self.assertIsNone(it["merchant"])

    def test_oversized_goes_to_review_oversized(self):
        it = _item("1", "big_video.zip", "", size=51 * 1024 * 1024)
        res = goblin.analyze([it], AS_OF)
        got = res["items"][0]
        self.assertEqual(got["category"], "Review")
        self.assertEqual(got["status"], "oversized")
        self.assertEqual(got["review_reason"], "oversized")
        self.assertEqual(res["summary"]["oversized"], 1)

    def test_duplicate_by_stem_and_size(self):
        text = "RECEIPT\nMerchant: 스타벅스\nTotal: ₩12,600\n"
        a = _item("orig", "receipt_starbucks_2026-12-25.txt", text)
        b = _item("copy", "receipt_starbucks_2026-12-25_copy.txt", text)
        res = goblin.analyze([b, a], AS_OF)
        by_id = {i["id"]: i for i in res["items"]}
        self.assertEqual(by_id["orig"]["category"], "Receipts")
        self.assertEqual(by_id["orig"]["status"], "ok")
        self.assertEqual(by_id["copy"]["category"], "Duplicates")
        self.assertEqual(by_id["copy"]["status"], "duplicate")
        self.assertEqual(by_id["copy"]["is_duplicate_of"], "orig")
        self.assertEqual(by_id["copy"]["proposed_folder"], "Goblin_Sorted/Review_Duplicates")
        self.assertEqual(res["summary"]["duplicates"], 1)

    def test_duplicate_original_prefers_name_without_copy_marker(self):
        text = "RECEIPT\nTotal: ₩1,000\n"
        a = _item("a", "receipt_x (1).txt", text, modified_at="2026-12-01T00:00:00Z")
        b = _item("b", "receipt_x.txt", text, modified_at="2026-12-02T00:00:00Z")
        res = goblin.analyze([a, b], AS_OF)
        by_id = {i["id"]: i for i in res["items"]}
        self.assertEqual(by_id["b"]["status"], "ok")
        self.assertEqual(by_id["a"]["status"], "duplicate")
        self.assertEqual(by_id["a"]["is_duplicate_of"], "b")

    def test_duplicate_by_sha1_even_with_different_name(self):
        a = _item("a", "receipt_one.txt", "hello", sha1="abcdef0123456789")
        b = _item("b", "totally_different.txt", "hello", sha1="abcdef0123456789")
        res = goblin.analyze([a, b], AS_OF)
        statuses = sorted(i["status"] for i in res["items"])
        self.assertEqual(statuses, ["duplicate", "ok"])

    def test_same_stem_different_size_is_not_duplicate(self):
        a = _item("a", "receipt_x.txt", "short")
        b = _item("b", "receipt_x (1).txt", "a much longer body for the same name")
        res = goblin.analyze([a, b], AS_OF)
        self.assertEqual(res["summary"]["duplicates"], 0)

    def test_duplicate_amount_not_counted_in_spend(self):
        text = "RECEIPT\nMerchant: 쿠팡\nTotal: ₩84,200\n"
        a = _item("a", "receipt_coupang_2026-12-18.txt", text)
        b = _item("b", "receipt_coupang_2026-12-18 (1).txt", text)
        res = goblin.analyze([a, b], AS_OF)
        self.assertEqual(res["summary"]["spend"], {"KRW": 84200})

    def test_merchant_from_json_quoted_key(self):
        text = '{\n  "merchant": "이마트 (emart)",\n  "total": "₩156,400"\n}\n'
        it = goblin.analyze([_item("1", "receipt_emart.json", text)], AS_OF)["items"][0]
        self.assertEqual(it["merchant"], "이마트 (emart)")
        self.assertEqual(it["amount"], 156400)

    def test_receipt_year_and_folder(self):
        it = goblin.analyze([_item("1", "receipt_x.txt", "RECEIPT\nDate: 2025-03-01\nTotal: ₩1,000")], AS_OF)["items"][0]
        self.assertEqual(it["year"], 2025)
        self.assertEqual(it["proposed_folder"], "Goblin_Sorted/2025/Receipts")


class ExpiryThresholdTests(unittest.TestCase):
    def _warranty_item(self, expiry: str):
        return _item("w", "warranty_thing.md", f"보증서\n구매일: 2025-01-01\n만료일: {expiry}\n")

    def test_days_left_boundaries(self):
        cases = [
            (date(2027, 1, 27), 30, "expiring_soon"),
            (date(2027, 1, 28), 31, "ok"),
            (date(2026, 12, 28), 0, "expiring_soon"),
            (date(2026, 12, 27), -1, "expired"),
            (AS_OF - timedelta(days=40), -40, "expired"),
        ]
        for exp, expect_days, expect_status in cases:
            res = goblin.analyze([self._warranty_item(exp.isoformat())], AS_OF)
            it = res["items"][0]
            self.assertEqual(it["days_left"], expect_days, exp)
            self.assertEqual(it["status"], expect_status, exp)

    def test_warranty_without_expiry_is_ok_but_flagged(self):
        res = goblin.analyze([_item("w", "warranty_mystery.txt", "보증서입니다. 날짜 없음.")], AS_OF)
        it = res["items"][0]
        self.assertEqual(it["category"], "Warranties")
        self.assertEqual(it["status"], "ok")
        self.assertIsNone(it["days_left"])
        self.assertEqual(it["review_reason"], "no_expiry")
        self.assertTrue(it["needs_review"])


class DemoInboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = goblin.analyze(goblin.build_demo_inbox(AS_OF), as_of=AS_OF)
        cls.summary = cls.res["summary"]
        cls.by_name = {i["name"]: i for i in cls.res["items"]}

    def test_demo_has_15_items(self):
        self.assertEqual(self.summary["total_items"], 15)
        self.assertEqual(len(self.res["items"]), 15)

    def test_demo_category_counts(self):
        self.assertEqual(
            self.summary["counts"],
            {"Receipts": 5, "Warranties": 4, "Manuals": 2, "Duplicates": 2, "Review": 2},
        )

    def test_demo_status_counts(self):
        sc = self.summary["status_counts"]
        self.assertEqual(sc["expiring_soon"], 2)
        self.assertEqual(sc["expired"], 1)
        self.assertEqual(sc["duplicate"], 2)
        self.assertEqual(sc["oversized"], 1)
        self.assertEqual(sc["ok"], 9)

    def test_demo_spend(self):
        self.assertEqual(self.summary["spend"], {"KRW": 281700, "USD": 129.99})
        self.assertEqual(self.summary["spend_by_category"], {"Receipts": {"KRW": 281700, "USD": 129.99}})

    def test_demo_reclaimable_bytes(self):
        self.assertEqual(self.summary["bytes_reclaimable"], 431_882_520)
        self.assertEqual(self.summary["bytes_reclaimable_human"], "411.9 MB")

    def test_demo_proposed_folders(self):
        self.assertEqual(
            self.summary["proposed_folders"],
            [
                "Goblin_Sorted/2025/Warranties",
                "Goblin_Sorted/2026/Receipts",
                "Goblin_Sorted/2026/Warranties",
                "Goblin_Sorted/Manuals",
                "Goblin_Sorted/Review_Duplicates",
            ],
        )

    def test_demo_warranty_watchlist_order(self):
        watch = self.summary["warranty_watchlist"]
        self.assertEqual([w["days_left"] for w in watch], [-40, 12, 25, 591])
        self.assertEqual([w["status"] for w in watch], ["expired", "expiring_soon", "expiring_soon", "ok"])

    def test_demo_specific_items(self):
        tv = self.by_name["warranty_samsung_tv_expires_2027-01-09.md"]
        self.assertEqual((tv["merchant"], tv["warranty_expiry"], tv["days_left"]), ("삼성전자 (Samsung)", "2027-01-09", 12))
        self.assertEqual(tv["proposed_folder"], "Goblin_Sorted/2026/Warranties")

        lg = self.by_name["warranty_lg_aircon_expired.txt"]
        self.assertEqual(lg["status"], "expired")
        self.assertEqual(lg["proposed_folder"], "Goblin_Sorted/2025/Warranties")

        amazon = self.by_name["receipt_amazon_2026-11-24.txt"]
        self.assertEqual((amazon["currency"], amazon["amount"]), ("USD", 129.99))
        self.assertEqual(amazon["date"], "2026-11-24")

        emart_dup = self.by_name["receipt_emart_2026-12-07 (1).json"]
        self.assertEqual(emart_dup["status"], "duplicate")
        self.assertEqual(emart_dup["duplicate_of_name"], "receipt_emart_2026-12-07.json")

        zip_item = self.by_name["family_trip_video_final.zip"]
        self.assertEqual(zip_item["status"], "oversized")
        self.assertIsNone(zip_item["merchant"])

    def test_demo_is_deterministic(self):
        again = goblin.analyze(goblin.build_demo_inbox(AS_OF), as_of=AS_OF)
        self.assertEqual(again["summary"], self.res["summary"])
        self.assertEqual([i["name"] for i in again["items"]], [i["name"] for i in self.res["items"]])

    def test_as_of_changes_expiring_counts(self):
        # A year later everything is long expired except Apple's 24-month cover.
        later = goblin.analyze(goblin.build_demo_inbox(AS_OF), as_of=date(2027, 12, 28))
        self.assertEqual(later["summary"]["expiring_soon"], 0)
        self.assertEqual(later["summary"]["expired"], 3)


class DemoBoxFilesFixtureTests(unittest.TestCase):
    """The uploadable fixture folder used for a 100% real LIVE Box demo."""

    @classmethod
    def setUpClass(cls):
        import hashlib

        folder = ROOT / "demo_box_files"
        items = []
        for p in sorted(folder.iterdir()):
            raw = p.read_bytes()
            items.append(
                {
                    "id": p.name,
                    "name": p.name,
                    "size": len(raw),
                    "sha1": hashlib.sha1(raw).hexdigest(),
                    "text": raw.decode("utf-8"),
                    "source": "box",
                }
            )
        cls.res = goblin.analyze(items, as_of=AS_OF)
        cls.summary = cls.res["summary"]

    def test_fixture_count_and_categories(self):
        self.assertEqual(self.summary["total_items"], 12)
        self.assertEqual(
            self.summary["counts"],
            {"Receipts": 4, "Warranties": 4, "Manuals": 2, "Duplicates": 2, "Review": 0},
        )

    def test_fixture_warranties_and_duplicates(self):
        self.assertEqual(self.summary["expiring_soon"], 2)
        self.assertEqual(self.summary["expired"], 1)
        self.assertEqual(self.summary["duplicates"], 2)
        self.assertEqual(self.summary["spend"], {"KRW": 253200, "USD": 129.99})
        self.assertEqual(
            self.summary["proposed_folders"],
            [
                "Goblin_Sorted/2025/Warranties",
                "Goblin_Sorted/2026/Receipts",
                "Goblin_Sorted/2026/Warranties",
                "Goblin_Sorted/Manuals",
                "Goblin_Sorted/Review_Duplicates",
            ],
        )


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = goblin.analyze(goblin.build_demo_inbox(AS_OF), as_of=AS_OF)
        cls.meta = {
            "mode": "demo",
            "source": "demo",
            "folder_id": "0",
            "generated_at": "2026-12-28T12:00:00Z",
            "connector_how": None,
            "env_token_keys_found": 0,
            "guardrail": None,
        }

    def test_markdown_sections_and_values(self):
        md = goblin.render_markdown(self.res, self.meta)
        for needle in (
            "# 🧾 Box Goblin Dossier",
            "## 📊 Summary",
            "## ⏳ Warranty Watchlist",
            "## 🧾 Receipts",
            "## 🛡️ Warranties",
            "## 📚 Manuals",
            "## 👯 Duplicates",
            "## 🗄️ Review",
            "## 📁 Proposed Folder Tree",
            "## 😈 Delete Guardrail Proof",
            "₩281,700 · $129.99",
            "411.9 MB",
            "Goblin_Sorted/2026/Receipts",
            "warranty_samsung_tv_expires_2027-01-09.md",
            "receipt_emart_2026-12-07 (1).json",
        ):
            self.assertIn(needle, md, needle)
        self.assertIn("Not run yet", md)

    def test_markdown_guardrail_section(self):
        meta = dict(
            self.meta,
            guardrail={
                "target": {"id": "demo-012", "name": "receipt_emart_2026-12-07 (1).json"},
                "request": {"method": "DELETE", "path": "/2.0/files/demo-012", "authorization_header_sent": False},
                "response": {"status": 403, "status_text": "Forbidden"},
                "gateway_blocked": True,
                "file_still_exists": True,
                "simulated": True,
            },
        )
        md = goblin.render_markdown(self.res, meta)
        self.assertIn("`DELETE /2.0/files/demo-012`", md)
        self.assertIn("`403 Forbidden` — BLOCKED", md)
        self.assertIn("Simulated gateway response", md)

    def test_ledger_structure(self):
        ledger = goblin.build_ledger(self.res, self.meta)
        self.assertEqual(ledger["generator"], "Box Receipt & Warranty Goblin")
        self.assertEqual(ledger["connector"], "box")
        self.assertFalse(ledger["token_in_sprite"])
        self.assertEqual(ledger["env_token_keys_found"], 0)
        self.assertEqual(ledger["summary"]["total_items"], 15)
        self.assertEqual(len(ledger["items"]), 15)
        self.assertFalse(ledger["safety"]["deletes_files"])
        self.assertIsNone(ledger["guardrail"])
        self.assertIn("Goblin_Sorted", ledger["folder_tree"])

    def test_render_tree(self):
        tree = goblin.render_tree(
            ["Goblin_Sorted/2025/Warranties", "Goblin_Sorted/2026/Receipts", "Goblin_Sorted/Manuals"]
        )
        self.assertIn("Goblin_Sorted", tree)
        self.assertIn("├── 2025", tree)
        self.assertIn("└── Manuals", tree)
        self.assertIn("│   └── Warranties", tree)

    def test_folder_prefixes(self):
        out = goblin.folder_prefixes(
            ["Goblin_Sorted/2026/Receipts", "Goblin_Sorted/2025/Warranties", "Goblin_Sorted/Manuals"]
        )
        self.assertEqual(
            out,
            [
                "Goblin_Sorted",
                "Goblin_Sorted/2025",
                "Goblin_Sorted/2026",
                "Goblin_Sorted/Manuals",
                "Goblin_Sorted/2025/Warranties",
                "Goblin_Sorted/2026/Receipts",
            ],
        )

    def test_human_bytes(self):
        self.assertEqual(goblin.human_bytes(0), "0 B")
        self.assertEqual(goblin.human_bytes(412), "412 B")
        self.assertEqual(goblin.human_bytes(2_516_582), "2.4 MB")
        self.assertEqual(goblin.human_bytes(431_882_240), "411.9 MB")
        self.assertEqual(goblin.human_bytes(2 * 1024**3), "2.0 GB")

    def test_fmt_spend(self):
        self.assertEqual(goblin.fmt_spend({"KRW": 281700, "USD": 129.99}), "₩281,700 · $129.99")
        self.assertEqual(goblin.fmt_spend({}), "—")


if __name__ == "__main__":
    unittest.main()
