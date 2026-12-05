"""API 키나 외부 라이브러리 없이 SQLite 저장 불변식을 검증한다."""

import tempfile
import unittest
from pathlib import Path

from lostfound_collector.storage import FoundItemStore, initialize_db


class FoundItemStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = Path(self.temp.name) / "nested" / "found.sqlite3"
        self.store = initialize_db(self.db_path)

    def item(self, atc_id="F202611260001", **changes):
        return {
            "source": "lost112", "atc_id": atc_id, "fd_sn": "1",
            "item_name": "검정 지갑", "found_date": "2026-11-26",
            "image_url": "https://example.com/photo.jpg",
            "image_path": "photos/photo.jpg", "image_sha256": "a" * 64,
            "image_width": 640, "image_height": 480,
            "raw_json": {"fdPrdtNm": "검정 지갑", "fdSn": "1"},
            **changes,
        }

    def test_persists_after_reopening_and_initialize_is_idempotent(self):
        item_id = self.store.upsert(self.item())
        reopened = FoundItemStore(self.db_path).initialize()
        self.assertEqual(reopened.count(), 1)
        record = reopened.get(item_id)
        self.assertEqual(record["item_name"], "검정 지갑")
        self.assertEqual(record["raw_json"]["fdPrdtNm"], "검정 지갑")
        self.assertTrue(record["fetched_at"].endswith("+00:00"))
        self.assertIsNone(reopened.get(item_id + 1))

    def test_upsert_preserves_id_and_composite_identity(self):
        first_id = self.store.upsert(self.item(fd_sn=1))
        updated_id = self.store.upsert(self.item(item_name="검정 반지갑"))
        self.assertEqual(first_id, updated_id)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.get(first_id)["item_name"], "검정 반지갑")
        self.store.upsert(self.item(fd_sn="2"))
        self.store.upsert(self.item(source="another-source"))
        self.assertEqual(self.store.count(), 3)
        self.assertEqual(self.store.existing_identities(), {
            ("lost112", "F202611260001", "1"),
            ("lost112", "F202611260001", "2"),
            ("another-source", "F202611260001", "1"),
        })

    def test_pagination_has_stable_order_and_total(self):
        older = self.store.upsert(self.item("OLD", found_date="2026-11-24"))
        middle = self.store.upsert(self.item("MIDDLE"))
        latest = self.store.upsert(self.item("LATEST"))
        page = self.store.list_items(limit=2)
        self.assertEqual(page["total"], 3)
        self.assertEqual([item["id"] for item in page["items"]], [latest, middle])
        self.assertEqual(self.store.list_items(limit=2, offset=2)["items"][0]["id"], older)
        self.assertEqual(self.store.list_items(offset=100)["items"], [])

    def test_rejects_missing_photos_and_unsafe_paths_without_partial_write(self):
        changes = [
            {"image_url": ""}, {"image_path": " "}, {"image_sha256": "invalid"},
            {"image_width": 0}, {"image_height": True}, {"atc_id": None},
            {"image_path": "../outside.jpg"}, {"image_path": "/outside.jpg"},
            {"image_path": "C:\\outside.jpg"}, {"image_path": "photos/../../outside.jpg"},
            {"image_path": "\\\\server\\share\\photo.jpg"},
        ]
        for change in changes:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    self.store.upsert(self.item(**change))
        self.assertEqual(self.store.count(), 0)

    def test_normalizes_paths_json_and_digest(self):
        item_id = self.store.upsert(self.item(
            image_path="photos\\one.jpg", image_sha256="B" * 64,
            raw_json='{"name": "지갑"}',
        ))
        record = self.store.get(item_id)
        self.assertEqual(record["image_path"], "photos/one.jpg")
        self.assertEqual(record["image_sha256"], "b" * 64)
        self.assertEqual(record["raw_json"], {"name": "지갑"})

    def test_invalid_pagination(self):
        for options in ({"limit": 0}, {"limit": True}, {"offset": -1}, {"offset": 1.5}):
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    self.store.list_items(**options)

    def test_unknown_found_date_is_last_for_both_date_sorts(self):
        unknown = self.store.upsert(self.item("ARCHIVE", found_date=""))
        self.store.upsert(self.item("DATED", found_date="2026-11-25"))
        for sort in ("newest", "oldest"):
            with self.subTest(sort=sort):
                self.assertEqual(self.store.list_items(sort=sort)["items"][-1]["id"], unknown)

    def test_search_all_fields_and_literal_wildcards(self):
        fields = ("item_name", "category", "sub_category", "color", "found_place",
                  "storage_place", "organization", "atc_id")
        for index, field in enumerate(fields):
            record = self.item(f"ROW{index}")
            record[field] = f"marker{index}"
            self.store.upsert(record)
        for index in range(len(fields)):
            with self.subTest(field=fields[index]):
                self.assertEqual(self.store.list_items(q=f" marker{index} ")["total"], 1)
        literal = self.store.upsert(self.item("LITERAL", item_name=r"100%_특가\지갑"))
        self.store.upsert(self.item("PLAIN", item_name="100원 특가 지갑"))
        for query in ("%", "_", "\\"):
            result = self.store.list_items(q=query)
            self.assertEqual([item["id"] for item in result["items"]], [literal])
        self.assertEqual(self.store.list_items(q="' OR 1=1 --")["total"], 0)

    def test_combined_filter_counts_and_ordering(self):
        first = self.store.upsert(self.item("FIRST", category="지갑", item_name="A 지갑", found_date="2026-01-01"))
        second = self.store.upsert(self.item("SECOND", category="지갑", item_name="B 지갑", found_date="2026-02-01"))
        self.store.upsert(self.item("BAG", category="가방", item_name="지갑 모양 가방", found_date="2026-03-01"))
        filtered = self.store.list_items(q="지갑", category=" 지갑 ", limit=1)
        self.assertEqual(filtered["total"], 2)
        self.assertEqual(filtered["items"][0]["id"], second)
        self.assertEqual(self.store.list_items(category="지")["total"], 0)
        self.assertEqual(self.store.list_items(category="지갑' OR 1=1 --")["total"], 0)
        self.assertEqual(self.store.list_items(category="지갑", offset=1)["items"][0]["id"], first)
        self.assertEqual(self.store.list_items(category="지갑", sort="oldest")["items"][0]["id"], first)
        self.assertEqual(self.store.list_items(category="지갑", sort="name")["items"][0]["id"], first)
        self.assertEqual(self.store.list_items(q="  ", category="  ")["total"], 3)
        with self.assertRaises(ValueError):
            self.store.list_items(sort="invalid")

    def test_stats_counts_categories_and_latest_collection(self):
        self.assertEqual(self.store.stats(), {"total": 0, "categories": [], "latest_fetched_at": None})
        self.store.upsert(self.item("ONE", category="지갑", fetched_at="2026-11-25T01:00:00+00:00"))
        self.store.upsert(self.item("TWO", category="지갑", fetched_at="2026-11-26T02:00:00+00:00"))
        self.store.upsert(self.item("THREE", category="가방", fetched_at="2026-11-26T01:00:00+00:00"))
        self.assertEqual(self.store.stats(), {"total": 3, "categories": [{"name": "지갑", "count": 2},
                                                                         {"name": "가방", "count": 1}],
                                             "latest_fetched_at": "2026-11-26T02:00:00+00:00"})


if __name__ == "__main__":
    unittest.main()
