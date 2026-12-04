"""등록 계약과 무손실 라벨 변환을 임시 파일/DB에서 검증한다."""
import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from jsonschema import Draft202012Validator

from lostfound_collector.migrate_repository_schema import migrate_annotation, migrate_database
from lostfound_collector.repo_contract import (
    ANNOTATION_FIELDS, UNKNOWN, annotation_schema, load_repository_contract,
    validate_annotation, validate_review_metadata, write_schema_artifacts,
)
from lostfound_collector.storage import initialize_db

LEGACY = {
    "item_name": "남색 휴대폰", "major_category": "휴대폰", "minor_category": "삼성휴대폰",
    "color": "남색", "appearance_condition": ["흠집"], "distinctive_features": "뒷면 원형 스티커",
    "image_quality": "좋음", "brand": "SAMSUNG", "has_personal_info": "없음",
}


class RepositoryContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.options = load_repository_contract()

    def test_reads_real_contract_without_importing_agent_or_executing_source(self):
        self.assertEqual((len(self.options["categories"]), len(self.options["colors"])), (17, 48))
        self.assertEqual(sum(len(group["minors"]) for group in self.options["categories"]), 86)
        source = self.root / "categories.py"
        source.write_text("raise RuntimeError('module must never execute')\nCATEGORIES: dict = {'가방':['기타가방']}\n"
                          "COLORS=['블랙(검정)색']\nTEMPLATE={}\nDEFAULT_TEMPLATE=['특이사항']\n", encoding="utf-8")
        result = load_repository_contract(source)
        self.assertEqual(result["templates"], {"가방": ["특이사항"]})
        source.write_text("CATEGORIES = dict()\nCOLORS=[]\nTEMPLATE={}\nDEFAULT_TEMPLATE=[]\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_repository_contract(source)

    def test_migrates_only_explicit_information_and_preserves_originals(self):
        annotation, metadata = migrate_annotation(LEGACY, self.options)
        self.assertEqual(set(annotation), ANNOTATION_FIELDS)
        self.assertEqual(annotation["color"], "다크블루(어두운파랑)색")
        self.assertEqual(annotation["item_name"], "휴대폰")
        self.assertEqual(annotation["features"]["제조사"], "SAMSUNG")
        self.assertEqual(annotation["features"]["모델명"], UNKNOWN)
        self.assertEqual(annotation["features"]["케이스"], UNKNOWN)
        self.assertEqual(annotation["features"]["특이사항"], "뒷면 원형 스티커; 외관 상태: 흠집")
        self.assertEqual(metadata["original_color"], "남색")
        self.assertEqual(metadata["original_item_name"], "남색 휴대폰")
        self.assertEqual(metadata["appearance_condition"], ["흠집"])
        self.assertEqual(set(annotation["features"]), set(self.options["templates"]["휴대폰"]))

    def test_unknown_category_transparency_and_removed_minor_are_not_guessed(self):
        annotation, metadata = migrate_annotation({**LEGACY, "major_category": None,
                                                   "minor_category": None, "color": "투명"}, self.options)
        self.assertIsNone(annotation["category"])
        self.assertIsNone(annotation["color"])
        self.assertEqual(annotation["sub_category"], "")
        self.assertEqual(set(annotation["features"]), set(self.options["default_template"]))
        validate_annotation(annotation, self.options)
        with self.assertRaises(ValueError):
            validate_annotation(annotation, self.options, require_complete=True)
        removed, metadata = migrate_annotation({**LEGACY, "major_category": "컴퓨터",
                                                "minor_category": "삼보노트북"}, self.options)
        self.assertEqual(removed["sub_category"], "")
        self.assertIn("legacy_sub_category_not_in_repository", metadata["migration_issues"])

    def test_card_and_certificate_templates_do_not_invent_private_values(self):
        card, _ = migrate_annotation({**LEGACY, "major_category": "카드", "minor_category": "교통카드",
                                      "brand": "티머니"}, self.options)
        self.assertEqual(card["features"], {"카드사": "티머니", "카드 종류": "교통카드",
                                            "카드 번호": UNKNOWN, "명의자": UNKNOWN})
        certificate, _ = migrate_annotation({**LEGACY, "major_category": "증명서", "minor_category": "면허증"}, self.options)
        self.assertEqual(certificate["features"], {"종류": "면허증", "발급기관": UNKNOWN, "명의자": UNKNOWN, "번호": UNKNOWN})

    def test_color_prefix_removed_but_brand_and_inner_colors_preserved(self):
        for name, expected in [("연한 초록색 지갑", "지갑"), ("검정·분홍색 니트", "니트"),
                               ("청록색 가방", "가방"), ("하늘색 모자", "모자"),
                               ("블랙야크 백팩", "블랙야크 백팩"), ("고리가 달린 흰 가방", "고리가 달린 흰 가방")]:
            with self.subTest(name=name):
                self.assertEqual(migrate_annotation({**LEGACY, "item_name": name})[0]["item_name"], expected)

    def test_json_schemas_and_runtime_enforce_exact_feature_keys(self):
        annotation, _ = migrate_annotation(LEGACY, self.options)
        strict, draft = annotation_schema(self.options), annotation_schema(self.options, draft=True)
        Draft202012Validator.check_schema(strict)
        Draft202012Validator.check_schema(draft)
        Draft202012Validator(strict).validate(annotation)
        unknown, _ = migrate_annotation({**LEGACY, "major_category": None, "minor_category": None, "color": None})
        Draft202012Validator(draft).validate(unknown)
        self.assertFalse(Draft202012Validator(strict).is_valid(unknown))
        for bad in [{**annotation, "extra": "no"}, {**annotation, "sub_category": "HP노트북"},
                    {**annotation, "features": {"모델명": UNKNOWN}},
                    {**annotation, "features": {**annotation["features"], "추가": UNKNOWN}}]:
            with self.subTest(bad=bad):
                self.assertFalse(Draft202012Validator(strict).is_valid(bad))
                with self.assertRaises(ValueError):
                    validate_annotation(bad, self.options)

    def test_metadata_is_separate_and_normalized(self):
        self.assertEqual(validate_review_metadata({}), {"appearance_condition": None, "image_quality": None,
                                                        "has_personal_info": None})
        with self.assertRaises(ValueError):
            validate_review_metadata({"appearance_condition": ["외관 이상 없음", "흠집"]})
        with self.assertRaises(ValueError):
            validate_review_metadata({"unrecognized": "value"})

    def test_generation_backs_up_v2_before_replacing_artifacts(self):
        schema_dir = self.root / "schema"
        schema_dir.mkdir()
        old = {"properties": {"major_category": {"type": "string"}}}
        (schema_dir / "visual_annotation.schema.json").write_text(json.dumps(old), encoding="utf-8")
        (schema_dir / "label_options.json").write_text('{"colors":["검정"]}', encoding="utf-8")
        report = write_schema_artifacts(schema_dir)
        backup = Path(report["legacy_backup"])
        self.assertEqual(json.loads((backup / "visual_annotation.schema.json").read_text()), old)
        self.assertEqual(json.loads((schema_dir / "label_options.json").read_text(encoding="utf-8"))["colors"], self.options["colors"])
        self.assertEqual(set(json.loads((schema_dir / "visual_annotation.schema.json").read_text(encoding="utf-8"))["properties"]), ANNOTATION_FIELDS)
        write_schema_artifacts(schema_dir)
        self.assertEqual(json.loads((backup / "visual_annotation.schema.json").read_text()), old)


class DatabaseMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "found.sqlite3"
        initialize_db(self.db)
        with closing(sqlite3.connect(self.db)) as connection:
            connection.executescript("""
                CREATE TABLE item_annotations (item_id INTEGER PRIMARY KEY,annotation_json TEXT NOT NULL,
                status TEXT NOT NULL,revision INTEGER NOT NULL,updated_at TEXT NOT NULL,model TEXT);
                CREATE TABLE annotation_history (id INTEGER PRIMARY KEY,item_id INTEGER,annotation_json TEXT,
                status TEXT,revision INTEGER,updated_at TEXT,model TEXT,UNIQUE(item_id,revision));
            """)
            for item_id, color in [(1, "남색"), (2, "투명")]:
                record = (item_id, json.dumps({**LEGACY, "color": color}, ensure_ascii=False), "reviewed", 1, "2026-11-26", "codex-direct")
                connection.execute("INSERT INTO item_annotations VALUES(?,?,?,?,?,?)", record)
                connection.execute("INSERT INTO annotation_history(item_id,annotation_json,status,revision,updated_at,model) VALUES(?,?,?,?,?,?)", record)
            connection.commit()

    def test_dryrun_apply_backup_history_and_idempotency(self):
        before = self.db.read_bytes()
        report = migrate_database(self.db)
        self.assertEqual((report["migration_candidates"], report["repository_compatible"], report["requires_review"]), (2, 1, 1))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse((self.root / "backups").exists())
        applied = migrate_database(self.db, apply=True)
        self.assertEqual(applied["migrated"], 2)
        with closing(sqlite3.connect(self.db)) as connection:
            current = connection.execute("SELECT annotation_json,status,revision,schema_version,review_metadata_json FROM item_annotations WHERE item_id=1").fetchone()
            self.assertEqual((current[1], current[2], current[3]), ("draft", 2, "3.0"))
            self.assertEqual(set(json.loads(current[0])), ANNOTATION_FIELDS)
            self.assertEqual(json.loads(current[4])["original_color"], "남색")
            history = connection.execute("SELECT annotation_json FROM annotation_history WHERE item_id=1 AND revision=1").fetchone()[0]
            self.assertEqual(json.loads(history), LEGACY)
            self.assertEqual(connection.execute("SELECT count(*) FROM annotation_history").fetchone()[0], 4)
        with closing(sqlite3.connect(applied["backup"])) as backup:
            self.assertEqual(json.loads(backup.execute("SELECT annotation_json FROM item_annotations WHERE item_id=1").fetchone()[0]), LEGACY)
        repeated = migrate_database(self.db, apply=True)
        self.assertEqual((repeated["migration_candidates"], repeated["migrated"]), (0, 0))

    def test_failure_during_history_write_rolls_back_entire_migration(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("""CREATE TRIGGER reject_new_history BEFORE INSERT ON annotation_history
                WHEN NEW.revision=2 BEGIN SELECT RAISE(ABORT,'test failure'); END""")
            connection.commit()
        with self.assertRaises(sqlite3.Error):
            migrate_database(self.db, apply=True)
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute("SELECT max(revision) FROM item_annotations").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM annotation_history").fetchone()[0], 2)
            self.assertEqual(json.loads(connection.execute("SELECT annotation_json FROM item_annotations WHERE item_id=1").fetchone()[0]), LEGACY)


if __name__ == "__main__":
    unittest.main()
