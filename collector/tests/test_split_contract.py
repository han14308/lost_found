"""선별 9필드 검수와 기존 8필드 저장소의 분리를 임시 DB에서 확인한다."""
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from lostfound_collector.annotations import (
    AnnotationConflict, AnnotationStore, AnnotationValidationError, load_label_options,
    validate_annotation,
)
from lostfound_collector.api import create_router
from lostfound_collector.common_contract import load_common_contract
from lostfound_collector.split_contract import (
    ANNOTATION_FIELDS, annotation_schema, load_split_contract,
)
from lostfound_collector.storage import FoundItemStore


LABEL = {"category": "가방", "sub_category": "백팩", "item_name": "백팩",
         "brand": "확인 불가", "material": "천", "shape": "앞면 주머니가 있는 배낭 형태",
         "color": "블랙(검정)색", "distinctive_features": "없음", "has_personal_info": "없음"}
OLD_LABEL = {key: value for key, value in LABEL.items() if key not in ("material", "shape")}
OLD_LABEL["material_shape"] = "앞면 주머니가 있는 배낭 형태"


class SplitContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.db = self.directory / "found.sqlite3"
        self.options = load_split_contract()
        self.options_path = self.directory / "split-options.json"
        self.options_path.write_text(json.dumps(self.options, ensure_ascii=False), encoding="utf-8")
        self.old_options_path = self.directory / "old-options.json"
        self.old_options = load_common_contract()
        self.old_options_path.write_text(json.dumps(self.old_options, ensure_ascii=False), encoding="utf-8")
        self.found = FoundItemStore(self.db).initialize()
        self.ids = [self.found.upsert({
            "source": "fixture", "atc_id": str(index), "fd_sn": "1", "item_name": "변경하지 않는 원본",
            "image_url": "https://example.com/image.jpg", "image_path": f"images/{index}.jpg",
            "image_sha256": str(index) * 64, "image_width": 640, "image_height": 480,
        }) for index in (1, 2)]
        self.store = AnnotationStore(self.db, self.options_path)

    def snapshot(self):
        with closing(sqlite3.connect(self.db)) as connection:
            return {table: connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                    for table in ("found_items", "item_annotations", "annotation_history")}

    def test_nine_fields_and_json_schema_match_common_pair_and_null_rules(self):
        self.assertEqual(self.options["schema_version"], "5.0")
        self.assertEqual(self.options["fields"], list(ANNOTATION_FIELDS))
        strict = Draft202012Validator(annotation_schema(self.options))
        draft = Draft202012Validator(annotation_schema(self.options, draft=True))
        strict.validate(LABEL)
        self.assertEqual(validate_annotation(LABEL, self.options, require_complete=True), LABEL)
        incomplete = {**LABEL, "category": None, "sub_category": None, "color": None}
        draft.validate(incomplete)
        self.assertEqual(validate_annotation(incomplete, self.options), incomplete)
        self.assertFalse(strict.is_valid(incomplete))
        with self.assertRaises(AnnotationValidationError):
            validate_annotation(incomplete, self.options, require_complete=True)
        invalid = [OLD_LABEL, {**LABEL, "material_shape": "합친 값"},
                   {key: value for key, value in LABEL.items() if key != "shape"},
                   {**LABEL, "material": None}, {**LABEL, "material": " "},
                   {**LABEL, "shape": []}, {**LABEL, "shape": "x" * 4001},
                   {**LABEL, "item_name": "x" * 201}, {**LABEL, "brand": None},
                   {**LABEL, "color": "검정"}, {**LABEL, "category": None},
                   {**LABEL, "sub_category": "기타 지갑"}, {**LABEL, "sub_category": ""},
                   {**LABEL, "has_personal_info": "확인 불가"}, {**LABEL, "has_personal_info": True}]
        for value in invalid:
            with self.subTest(value=value):
                self.assertFalse(draft.is_valid(value))
                with self.assertRaises(AnnotationValidationError):
                    validate_annotation(value, self.options)
        normalized = validate_annotation({**LABEL, "material": " 천 ", "shape": " 사각형 "}, self.options)
        self.assertEqual((normalized["material"], normalized["shape"]), ("천", "사각형"))

    def test_personal_number_checks_include_both_split_fields(self):
        for field in ("item_name", "brand", "material", "shape", "distinctive_features"):
            with self.subTest(field=field), self.assertRaises(AnnotationValidationError):
                validate_annotation({**LABEL, field: "번호 010-1234-5678"}, self.options)

    def test_missing_option_version_keeps_v4_and_other_versions_fail(self):
        without_version = {key: value for key, value in self.old_options.items() if key != "schema_version"}
        self.assertEqual(validate_annotation(OLD_LABEL, without_version), OLD_LABEL)
        with self.assertRaises(AnnotationValidationError):
            validate_annotation(LABEL, without_version)
        for version in ("3.0", "6.0", None, 5):
            bad = {**self.options, "schema_version": version}
            with self.subTest(version=version), self.assertRaises(AnnotationValidationError):
                validate_annotation(LABEL, bad)
        self.options_path.write_text(json.dumps({**self.options, "schema_version": "6.0"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_label_options(self.options_path)

    def test_v5_pending_save_review_reopen_and_readonly_metadata(self):
        self.assertEqual(self.store.get(self.ids[0])["schema_version"], "5.0")
        self.store.initialize()
        original = self.snapshot()["found_items"]
        first = self.store.save(self.ids[0], LABEL, review_metadata={
            "original_color": "검정", "visual_review_notes": ["재질과 형태를 별도로 확인"],
            "visual_review_method": "codex-direct-visual", "image_quality": "좋음"})
        self.assertEqual((first["schema_version"], first["revision"]), ("5.0", 1))
        self.assertEqual(set(first["annotation"]), set(ANNOTATION_FIELDS))
        second = self.store.save(self.ids[0], {**LABEL, "shape": "사각형 몸체와 앞면 주머니"},
                                 status="reviewed", expected_revision=1, schema_version="5.0")
        self.assertTrue(second["schema_compatible"])
        self.assertEqual(second["review_metadata"], first["review_metadata"])
        reopened = AnnotationStore(self.db, self.options_path)
        self.assertEqual(reopened.get(self.ids[0]), second)
        self.assertEqual(reopened.get(self.ids[1])["schema_version"], "5.0")
        self.assertEqual(reopened.stats(), {"total": 2, "pending": 1, "draft": 0, "reviewed": 1})
        snapshot = self.snapshot()
        self.assertEqual(snapshot["found_items"], original)
        with closing(sqlite3.connect(self.db)) as connection:
            history = connection.execute(
                "SELECT schema_version, annotation_json, revision FROM annotation_history ORDER BY revision"
            ).fetchall()
        self.assertEqual([(version, revision) for version, _, revision in history], [("5.0", 1), ("5.0", 2)])
        self.assertTrue(all(set(json.loads(label)) == set(ANNOTATION_FIELDS) for _, label, _ in history))

    def test_v5_incomplete_draft_cannot_be_marked_reviewed(self):
        self.store.initialize()
        incomplete = {**LABEL, "sub_category": None, "color": None}
        saved = self.store.save(self.ids[0], incomplete)
        self.assertFalse(saved["schema_compatible"])
        self.assertTrue(saved["validation_errors"])
        before = self.snapshot()
        with self.assertRaises(AnnotationValidationError):
            self.store.save(self.ids[0], incomplete, status="reviewed", expected_revision=1)
        self.assertEqual(self.snapshot(), before)

    def test_v5_concurrent_edits_keep_one_revision(self):
        self.store.initialize()
        def save_once(material):
            try:
                return self.store.save(self.ids[0], {**LABEL, "material": material})
            except AnnotationConflict as error:
                return error
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(save_once, ("천", "확인 불가")))
        self.assertEqual(sum(isinstance(value, AnnotationConflict) for value in results), 1)
        self.assertEqual(self.store.get(self.ids[0])["revision"], 1)
        self.assertEqual(len(self.snapshot()["annotation_history"]), 1)

    def test_explicit_versions_and_wrong_options_cannot_write_original_v4_db(self):
        old = AnnotationStore(self.db, self.old_options_path).initialize()
        old.save(self.ids[0], OLD_LABEL)
        before = self.snapshot()
        for version in ("5.0", None):
            with self.subTest(version=version), self.assertRaises(AnnotationValidationError):
                old.save(self.ids[0], OLD_LABEL, expected_revision=1, schema_version=version)
        for item_id, revision in ((self.ids[0], 1), (self.ids[1], 0)):
            with self.subTest(item_id=item_id), self.assertRaises(AnnotationValidationError):
                self.store.save(item_id, LABEL, expected_revision=revision)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.store.get(self.ids[0])["schema_compatible"])
        self.assertTrue(old.get(self.ids[0])["schema_compatible"])

    def test_v4_cannot_overwrite_or_mix_into_v5_db(self):
        self.store.initialize()
        self.store.save(self.ids[0], LABEL)
        before = self.snapshot()
        with self.assertRaises(AnnotationValidationError):
            self.store.save(self.ids[0], LABEL, expected_revision=1, schema_version="4.0")
        old = AnnotationStore(self.db, self.old_options_path)
        for item_id, revision in ((self.ids[0], 1), (self.ids[1], 0)):
            with self.subTest(item_id=item_id), self.assertRaises(AnnotationValidationError):
                old.save(item_id, OLD_LABEL, expected_revision=revision)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(old.get(self.ids[0])["schema_compatible"])

    def test_existing_api_routes_use_v5_options_for_read_and_write(self):
        self.store.initialize()
        app = FastAPI()
        app.include_router(create_router(self.db, options_path=self.options_path))
        with TestClient(app, base_url="http://127.0.0.1:8001", client=("127.0.0.1", 12345)) as client:
            endpoint = f"/api/found-items/{self.ids[0]}/annotation"
            self.assertEqual(client.get("/api/annotation-options").json()["schema_version"], "5.0")
            self.assertEqual(client.get(endpoint).json()["schema_version"], "5.0")
            response = client.put(endpoint, json={"annotation": LABEL, "status": "draft", "expected_revision": 0})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["schema_version"], "5.0")
            self.assertEqual(response.json()["annotation"], LABEL)
            self.assertEqual(client.get(endpoint).json(), response.json())
            old_body = {"annotation": OLD_LABEL, "status": "draft", "expected_revision": 1}
            self.assertEqual(client.put(endpoint, json=old_body).status_code, 422)
        self.assertEqual(self.store.get(self.ids[0])["revision"], 1)


if __name__ == "__main__":
    unittest.main()
