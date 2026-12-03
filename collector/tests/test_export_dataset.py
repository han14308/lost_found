import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from lostfound_collector.annotations import AnnotationStore
from lostfound_collector.export_dataset import export_dataset
from lostfound_collector.storage import FoundItemStore


class DatasetExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "found.sqlite3"
        self.store = FoundItemStore(self.path).initialize()

    def item(self, atc_id="F-1", digest="a" * 64):
        return dict(source="police", atc_id=atc_id, fd_sn="1", item_name="지갑",
                    category="지갑", sub_category="기타 지갑", color="그레이(회)",
                    image_url="https://example.com/photo.jpg", image_path="images/photo.jpg",
                    image_sha256=digest, image_width=640, image_height=480, raw_json={})

    def test_export_preserves_source_metadata_without_inventing_labels(self):
        self.store.upsert(self.item())
        summary = export_dataset(self.path)
        record = json.loads((self.path.parent / "dataset.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(summary["records"], 1)
        self.assertEqual(record["sources"][0]["source_metadata"]["color"], "그레이(회)")
        self.assertEqual(record["annotation_status"], "pending")
        self.assertIsNone(record["visual_annotation"])

    def test_duplicate_sources_survive_in_one_asset(self):
        item_id = self.store.upsert(self.item())
        record = self.store.get(item_id)
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("CREATE TABLE dataset_sources (id INTEGER PRIMARY KEY, canonical_item_id INTEGER, source TEXT, source_record_key TEXT, original_name TEXT, archive_sha256 TEXT, raw_record_json TEXT)")
            for n, color in enumerate(("그레이(회)", "오렌지"), 1):
                connection.execute("INSERT INTO dataset_sources VALUES (?,?,?,?,?,?,?)",
                                   (n, item_id, "police", f"record-{n}", "", "",
                                    json.dumps({**record, "color": color}, ensure_ascii=False)))
        summary = export_dataset(self.path)
        record = json.loads((self.path.parent / "dataset.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(summary["source_records"], 2)
        self.assertEqual([row["source_metadata"]["color"] for row in record["sources"]], ["그레이(회)", "오렌지"])

    def test_export_refuses_duplicate_photos(self):
        self.store.upsert(self.item())
        self.store.upsert(self.item("F-2"))
        with self.assertRaisesRegex(ValueError, "동일한 사진"):
            export_dataset(self.path)
        self.assertFalse((self.path.parent / "dataset.jsonl").exists())

    def test_export_uses_latest_annotation_and_preserves_review_status(self):
        reviewed_id = self.store.upsert(self.item())
        draft_id = self.store.upsert(self.item("F-2", "b" * 64))
        pending_id = self.store.upsert(self.item("F-3", "c" * 64))
        annotations = AnnotationStore(self.path).initialize()
        label = {
            "item_name": "지갑", "category": "지갑", "sub_category": "기타 지갑",
            "color": "블랙(검정)색",
            "brand": "없음", "material_shape": "반지갑 형태",
            "distinctive_features": "가장자리에 마모가 보임", "has_personal_info": "없음",
        }
        metadata = {"appearance_condition": ["마모"], "image_quality": "좋음", "has_personal_info": "없음"}
        annotations.save(reviewed_id, label, model="codex-direct-visual", review_metadata=metadata)
        annotations.save(draft_id, label, model="codex-direct-visual")
        corrected = {**label, "item_name": "작은 지갑", "color": "화이트(흰)색"}
        annotations.save(reviewed_id, corrected, status="reviewed", expected_revision=1)

        summary = export_dataset(self.path)
        records = {
            record["catalog_id"]: record for record in (
                json.loads(line) for line in (self.path.parent / "dataset.jsonl").read_text(encoding="utf-8").splitlines()
            )
        }
        self.assertEqual(summary["annotation_status"], {"pending": 1, "draft": 1, "reviewed": 1})
        self.assertEqual(summary["annotation_schema_version"], "4.0")
        self.assertEqual(summary["schema_compatible_records"], 2)
        self.assertEqual(summary["training_pending_records"], 1)
        self.assertEqual(records[reviewed_id]["annotation_status"], "reviewed")
        self.assertEqual(records[reviewed_id]["visual_annotation"], corrected)
        self.assertEqual(records[reviewed_id]["review_metadata"], metadata)
        self.assertEqual(records[draft_id]["annotation_status"], "draft")
        self.assertEqual(records[draft_id]["visual_annotation"], label)
        self.assertEqual(records[pending_id]["annotation_status"], "pending")
        self.assertIsNone(records[pending_id]["visual_annotation"])
        self.assertEqual(records[reviewed_id]["sources"][0]["source_metadata"]["color"], "그레이(회)")
        self.assertEqual(self.store.get(reviewed_id)["item_name"], "지갑")

    def test_unresolved_color_is_preserved_and_excluded_only_from_strict_export(self):
        item_id = self.store.upsert(self.item())
        annotations = AnnotationStore(self.path).initialize()
        label = {"category": "기타물품", "sub_category": "기타", "item_name": "투명 케이스",
                 "color": None, "brand": "없음", "material_shape": "직사각형 케이스",
                 "distinctive_features": "투명한 표면", "has_personal_info": "없음"}
        annotations.save(item_id, label)
        summary = export_dataset(self.path)
        all_record = json.loads((self.path.parent / "dataset.jsonl").read_text(encoding="utf-8"))
        pending = json.loads((self.path.parent / "training_items_pending.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(all_record["visual_annotation"], label)
        self.assertFalse(all_record["schema_compatible"])
        self.assertEqual(pending["item"], label)
        self.assertEqual((self.path.parent / "training_items.jsonl").read_text(encoding="utf-8"), "")
        self.assertEqual(summary["records"], 1)

    def test_old_schema_is_not_silently_exported_as_new(self):
        self.store.upsert(self.item())
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("CREATE TABLE item_annotations (item_id INTEGER, annotation_json TEXT, status TEXT)")
        with self.assertRaisesRegex(ValueError, "이전 판독 스키마"):
            export_dataset(self.path)


if __name__ == "__main__":
    unittest.main()
