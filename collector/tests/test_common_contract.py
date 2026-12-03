"""새 8필드의 조건부 분류 검증과 일괄 판독 적용의 무손실 동작을 확인한다."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from jsonschema import Draft202012Validator
from lostfound_collector.annotations import AnnotationStore
from lostfound_collector.common_contract import annotation_schema, load_common_contract, validate_annotation
from lostfound_collector.import_visual_labels import import_labels
from lostfound_collector.storage import FoundItemStore

LABEL = {"category": "가방", "sub_category": "가방", "item_name": "백팩",
         "brand": "확인 불가", "material_shape": "백팩 형태", "color": "블랙(검정)색",
         "distinctive_features": "앞면 주머니", "has_personal_info": "없음"}


class CommonContractTests(unittest.TestCase):
    def test_conditional_enums_and_free_text_match_json_schema(self):
        options = load_common_contract()
        strict = Draft202012Validator(annotation_schema(options))
        draft = Draft202012Validator(annotation_schema(options, draft=True))
        strict.validate(LABEL)
        validate_annotation(LABEL, options, require_complete=True)
        incomplete = {**LABEL, "sub_category": None, "color": None}
        draft.validate(incomplete)
        validate_annotation(incomplete, options)
        self.assertFalse(strict.is_valid(incomplete))
        for bad in ({**LABEL, "size": "작음"}, {**LABEL, "sub_category": "기타 지갑"},
                    {**LABEL, "sub_category": ""}, {**LABEL, "has_personal_info": "확인 불가"},
                    {**LABEL, "material_shape": "   "}, {**LABEL, "color": "검정"}):
            self.assertFalse(draft.is_valid(bad))
            with self.assertRaises(ValueError):
                validate_annotation(bad, options)
        for field in ("item_name", "brand", "material_shape", "distinctive_features"):
            strict.validate({**LABEL, field: "팀이 자유롭게 입력한 문자열"})


class VisualImportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db = self.root / "found.sqlite3"
        found = FoundItemStore(self.db).initialize()
        self.ids = []
        for index in range(2):
            content = f"unchanged-source-photo-{index}".encode()
            path = self.root / "images" / f"{index}.jpg"
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)
            self.ids.append(found.upsert({"source": "fixture", "atc_id": str(index), "fd_sn": "1",
                "item_name": "원본 이름", "image_path": f"images/{index}.jpg", "image_url": "https://example.com/image.jpg",
                "image_sha256": hashlib.sha256(content).hexdigest(), "image_width": 10, "image_height": 10}))
        AnnotationStore(self.db).initialize()
        legacy = json.dumps({"category": "가방", "sub_category": "기타가방", "item_name": "이전 판독",
                             "color": "블랙(검정)색", "features": {"브랜드": "확인 불가"}})
        with closing(sqlite3.connect(self.db)) as connection, connection:
            for table in ("item_annotations", "annotation_history"):
                for item_id in self.ids:
                    connection.execute(f"INSERT INTO {table} (item_id,annotation_json,status,revision,updated_at,schema_version) VALUES (?,?,'draft',1,'old','3.0')", (item_id, legacy))
        self.path = self.root / "labels.json"
        self.entries = [{"id": item_id, "annotation": LABEL, "review_notes": []} for item_id in self.ids]
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.entries, ensure_ascii=False), encoding="utf-8")

    def snapshot(self):
        with closing(sqlite3.connect(self.db)) as connection, connection:
            return {table: connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                    for table in ("found_items", "item_annotations", "annotation_history")}

    def test_backup_history_preservation_and_idempotency(self):
        before = self.snapshot()
        self.assertEqual(import_labels([self.path], self.db)["candidates"], 2)
        self.assertEqual(self.snapshot(), before)
        report = import_labels([self.path], self.db, apply=True)
        self.assertEqual((report["applied"], report["ready"]), (2, 2))
        self.assertTrue(Path(report["backup"]).is_file())
        after = self.snapshot()
        self.assertEqual(after["found_items"], before["found_items"])
        self.assertEqual(after["annotation_history"][:2], before["annotation_history"])
        self.assertEqual(len(after["annotation_history"]), 4)
        self.assertEqual(import_labels([self.path], self.db, apply=True)["applied"], 0)
        self.assertEqual(self.snapshot(), after)
        self.entries[0]["review_notes"] = ["새로 수정한 메모"]
        self.write()
        with self.assertRaisesRegex(ValueError, "덮어쓸 수 없습니다"):
            import_labels([self.path], self.db, apply=True)
        self.assertEqual(self.snapshot(), after)

    def test_missing_or_duplicate_labels_never_modify_db(self):
        before = self.snapshot()
        self.entries.pop()
        self.write()
        with self.assertRaisesRegex(ValueError, "누락"):
            import_labels([self.path], self.db, apply=True)
        self.entries.append(self.entries[0])
        self.write()
        with self.assertRaisesRegex(ValueError, "중복"):
            import_labels([self.path], self.db, apply=True)
        self.assertEqual(self.snapshot(), before)

    def test_changed_photo_aborts_and_history_error_rolls_back(self):
        before = self.snapshot()
        photo = self.root / "images/0.jpg"
        original = photo.read_bytes()
        photo.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "해시"):
            import_labels([self.path], self.db, apply=True)
        self.assertEqual(self.snapshot(), before)
        photo.write_bytes(original)
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute(f"CREATE TRIGGER reject_history BEFORE INSERT ON annotation_history WHEN NEW.item_id={self.ids[1]} BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            import_labels([self.path], self.db, apply=True)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
