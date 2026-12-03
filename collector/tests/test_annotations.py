"""검수 검증·변경 이력·동시 수정·로컬 저장 경계를 임시 DB로 확인한다."""
import copy
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from lostfound_collector.annotations import (
    AnnotationConflict, AnnotationNotFound, AnnotationNotInitialized, AnnotationStore,
    AnnotationValidationError, validate_annotation, validate_review_metadata,
)
from lostfound_collector.api import create_router
from lostfound_collector.storage import FoundItemStore


OPTIONS = {
    "colors": ["블랙(검정)색", "화이트(흰)색", "그레이(회)색"],
    "appearance_conditions": ["외관 이상 없음", "흠집", "파손", "오염", "변색", "마모", "젖음"],
    "image_qualities": ["좋음", "흐릿함"],
    "personal_info_values": ["있음", "없음"],
    "categories": [
        {"major_code": "PRA000", "major_name": "가방", "minors": [
            {"minor_code": "PRA100", "minor_name": "여성용가방"},
            {"minor_code": "PRA300", "minor_name": "기타가방"}]},
        {"major_code": "PRH000", "major_name": "지갑", "minors": [
            {"minor_code": "PRH100", "minor_name": "여성용 지갑"}]},
    ],
    "templates": {"지갑": ["브랜드", "재질", "형태", "내용물", "특이사항"]},
    "default_template": ["브랜드", "재질/형태", "크기", "특이사항"],
}
LABEL = {
    "item_name": "배낭", "category": "가방", "sub_category": "기타가방",
    "color": "블랙(검정)색", "brand": "없음", "material_shape": "백팩 형태",
    "distinctive_features": "앞면 아래에 작은 흠집", "has_personal_info": "없음",
}

METADATA = {"appearance_condition": ["흠집"], "image_quality": "좋음", "has_personal_info": "없음"}


class AnnotationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.db = self.directory / "found.sqlite3"
        self.options_path = self.directory / "options.json"
        self.options_path.write_text(json.dumps(OPTIONS, ensure_ascii=False), encoding="utf-8")
        self.found = FoundItemStore(self.db).initialize()
        self.annotations = AnnotationStore(self.db, self.options_path)
        self.first = self.add_item("FIRST", "첫 원본 가방", "가방")

    def add_item(self, identity, name, category):
        return self.found.upsert({
            "source": "fixture", "atc_id": identity, "fd_sn": "1", "item_name": name,
            "category": category, "found_date": "2026-11-26", "image_url": "https://example.com/image.jpg",
            "image_path": "images/test.jpg", "image_sha256": "a" * 64,
            "image_width": 640, "image_height": 480,
        })

    def client(self, *, base_url="http://127.0.0.1:8001", address="127.0.0.1"):
        app = FastAPI()
        app.include_router(create_router(self.db, options_path=self.options_path))
        client = TestClient(app, base_url=base_url, client=(address, 12345))
        self.addCleanup(client.close)
        return client

    def history(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(
                "SELECT * FROM annotation_history ORDER BY revision"
            )]

    def test_gallery_uses_labels_for_display_search_and_category_without_changing_source(self):
        self.annotations.initialize()
        label = {**LABEL, "item_name": "검수한 작은 지갑", "category": "지갑",
                 "sub_category": "여성용 지갑", "brand": "사진에서 읽은 상표",
                 "material_shape": "삼단 접이식 형태"}
        self.annotations.save(self.first, label)
        result = self.found.list_items(q="사진에서 읽은 상표", category="지갑")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["annotation"], label)
        self.assertEqual(self.found.list_items(category="가방")["total"], 0)
        self.assertEqual(self.found.stats()["categories"], [{"name": "지갑", "count": 1}])
        self.assertEqual(self.found.get(self.first)["item_name"], "첫 원본 가방")
        self.assertEqual(self.found.get(self.first)["category"], "가방")

    def test_read_before_initialize_does_not_create_tables_or_database(self):
        expected = {"item_id": self.first, "annotation": None, "status": "pending",
                    "revision": 0, "updated_at": None, "model": None, "schema_version": "4.0",
                    "review_metadata": {key: None for key in METADATA},
                    "schema_compatible": False, "validation_errors": []}
        self.assertEqual(self.annotations.get(self.first), expected)
        self.assertEqual(self.annotations.stats(), {"total": 1, "pending": 1, "draft": 0, "reviewed": 0})
        self.assertEqual(self.found.list_items(annotation_status="pending")["total"], 1)
        self.assertEqual(self.found.list_items(annotation_status="reviewed")["total"], 0)
        with closing(sqlite3.connect(self.db)) as connection:
            self.assertIsNone(connection.execute(
                "SELECT name FROM sqlite_master WHERE name='item_annotations'"
            ).fetchone())
        missing = AnnotationStore(self.directory / "missing.db", self.options_path)
        self.assertEqual(missing.stats(), {"total": 0, "pending": 0, "draft": 0, "reviewed": 0})
        with self.assertRaises(AnnotationNotFound):
            missing.get(1)
        with self.assertRaises(AnnotationNotInitialized):
            missing.initialize()
        self.assertFalse(missing.db_path.exists())
        with self.assertRaises(AnnotationNotInitialized):
            self.annotations.save(self.first, LABEL)

    def test_save_persists_revisions_audit_and_preserves_source(self):
        original = self.found.get(self.first)
        self.annotations.initialize().initialize()
        first = self.annotations.save(self.first, LABEL, model="codex-direct-visual",
                                      review_metadata={**METADATA, "original_color": "검정"})
        self.assertEqual((first["status"], first["revision"], first["model"]),
                         ("draft", 1, "codex-direct-visual"))
        updated = {**LABEL, "color": "그레이(회)색"}
        second = self.annotations.save(self.first, updated, status="reviewed", expected_revision=1)
        reopened = AnnotationStore(self.db, self.options_path)
        self.assertEqual(reopened.get(self.first), second)
        self.assertEqual((second["status"], second["revision"], second["model"]), ("reviewed", 2, None))
        self.assertTrue(second["schema_compatible"])
        self.assertEqual(second["schema_version"], "4.0")
        self.assertEqual(second["review_metadata"], first["review_metadata"])
        self.assertEqual(self.found.get(self.first), original)
        history = self.history()
        self.assertEqual([row["revision"] for row in history], [1, 2])
        self.assertEqual(json.loads(history[0]["annotation_json"]), LABEL)
        self.assertEqual(history[0]["model"], "codex-direct-visual")
        self.assertEqual(json.loads(history[1]["annotation_json"]), updated)
        self.assertEqual(history[1]["schema_version"], "4.0")
        self.assertEqual(json.loads(history[1]["review_metadata_json"]), first["review_metadata"])

    def test_stale_and_concurrent_writes_do_not_overwrite_or_append_history(self):
        self.annotations.initialize()
        def save_once(color):
            try:
                return self.annotations.save(self.first, {**LABEL, "color": color})
            except AnnotationConflict as error:
                return error
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(save_once, ["블랙(검정)색", "그레이(회)색"]))
        self.assertEqual(sum(isinstance(result, AnnotationConflict) for result in results), 1)
        self.assertEqual(self.annotations.get(self.first)["revision"], 1)
        self.assertEqual(len(self.history()), 1)
        with self.assertRaises(AnnotationConflict) as context:
            self.annotations.save(self.first, LABEL, expected_revision=0)
        self.assertEqual(context.exception.current_revision, 1)
        self.assertEqual(len(self.history()), 1)

    def test_validation_rejects_invalid_types_pairs_and_extra_keys(self):
        unknown = {**LABEL, "category": None, "sub_category": None, "color": None}
        self.assertEqual(validate_annotation(unknown, OPTIONS), unknown)
        with self.assertRaises(AnnotationValidationError):
            validate_annotation(unknown, OPTIONS, require_complete=True)
        invalid = [
            {**LABEL, "extra": "x"}, {key: value for key, value in LABEL.items() if key != "brand"},
            {**LABEL, "category": None}, {**LABEL, "sub_category": "여성용 지갑"},
            {**LABEL, "category": "PRA000"}, {**LABEL, "color": "검정"},
            {**LABEL, "color": {"primary": "검정"}}, {**LABEL, "item_name": 123},
            {**LABEL, "brand": None}, {**LABEL, "material_shape": []},
            {**LABEL, "size": "크기"}, {**LABEL, "features": {}},
            {**LABEL, "brand": "   "}, {**LABEL, "has_personal_info": True},
            {**LABEL, "has_personal_info": "확인 불가"},
            {**LABEL, "distinctive_features": "전화번호 010-1234-5678"},
            {**LABEL, "distinctive_features": "번호 1234-5678-9012-3456"},
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(AnnotationValidationError):
                validate_annotation(value, OPTIONS)
        self.assertEqual(validate_annotation({**LABEL, "brand": "자유 입력 상표", "material_shape": "자유 입력 형태"}, OPTIONS)["brand"], "자유 입력 상표")

    def test_review_metadata_validation(self):
        self.assertEqual(validate_review_metadata(METADATA), METADATA)
        invalid = [
            {**METADATA, "appearance_condition": ["외관 이상 없음", "흠집"]},
            {**METADATA, "appearance_condition": ["흠집", "흠집"]},
            {**METADATA, "appearance_condition": []},
            {**METADATA, "appearance_condition": "흠집"},
            {**METADATA, "appearance_condition": [True]},
            {**METADATA, "image_quality": "clear"}, {**METADATA, "has_personal_info": True},
            {**METADATA, "unexpected": "value"},
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(AnnotationValidationError):
                validate_review_metadata(value)

    def test_incomplete_draft_cannot_be_marked_reviewed(self):
        self.annotations.initialize()
        unknown = {**LABEL, "category": None, "sub_category": None, "color": None}
        first = self.annotations.save(self.first, unknown)
        self.assertFalse(first["schema_compatible"])
        self.assertTrue(first["validation_errors"])
        with self.assertRaises(AnnotationValidationError):
            self.annotations.save(self.first, unknown, status="reviewed", expected_revision=1)
        self.assertEqual(self.annotations.get(self.first)["revision"], 1)
        self.assertEqual(len(self.history()), 1)

    def test_initialization_adds_versions_without_rewriting_legacy_history(self):
        legacy = {"item_name": "검정 배낭", "major_category": "가방", "minor_category": "기타가방",
                  "color": "검정", "appearance_condition": ["흠집"], "distinctive_features": "흠집",
                  "image_quality": "좋음", "brand": "없음", "has_personal_info": "없음"}
        with closing(sqlite3.connect(self.db)) as connection:
            connection.executescript("""
                CREATE TABLE item_annotations (item_id INTEGER PRIMARY KEY, annotation_json TEXT NOT NULL,
                    status TEXT NOT NULL, revision INTEGER NOT NULL, updated_at TEXT NOT NULL, model TEXT);
                CREATE TABLE annotation_history (id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL,
                    annotation_json TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL,
                    updated_at TEXT NOT NULL, model TEXT, UNIQUE(item_id, revision));
            """)
            for table in ("item_annotations", "annotation_history"):
                connection.execute(f"INSERT INTO {table} (item_id, annotation_json, status, revision, updated_at) "
                                   "VALUES (?, ?, 'draft', 1, '2026-11-26')", (self.first, json.dumps(legacy)))
            connection.commit()
        before = self.annotations.get(self.first)
        self.assertEqual(before["schema_version"], "2.0")
        self.assertEqual(before["annotation"], legacy)
        self.assertFalse(before["schema_compatible"])
        self.annotations.initialize().initialize()
        self.assertEqual(self.annotations.get(self.first), before)
        self.annotations.save(self.first, LABEL, expected_revision=1, review_metadata=METADATA)
        history = self.history()
        self.assertEqual([row["schema_version"] for row in history], ["2.0", "4.0"])
        self.assertEqual(json.loads(history[0]["annotation_json"]), legacy)
        self.assertEqual(json.loads(history[0]["review_metadata_json"]), {})

    def test_stats_and_filtered_pagination_use_original_source_filters(self):
        self.annotations.initialize()
        second = self.add_item("SECOND", "둘 원본 가방", "가방")
        third = self.add_item("THIRD", "셋 원본 지갑", "지갑")
        self.annotations.save(self.first, LABEL)
        self.annotations.save(second, LABEL, status="reviewed")
        self.assertEqual(self.annotations.stats(), {"total": 3, "pending": 1, "draft": 1, "reviewed": 1})
        page = self.found.list_items(annotation_status="reviewed", q="원본", category="가방", limit=1)
        self.assertEqual((page["total"], page["items"][0]["id"]), (1, second))
        self.assertEqual(page["items"][0]["annotation_status"], "reviewed")
        self.assertEqual(self.found.list_items(annotation_status="pending")["items"][0]["id"], third)
        empty_page = self.found.list_items(annotation_status="reviewed", limit=1, offset=1)
        self.assertEqual((empty_page["total"], empty_page["items"]), (1, []))

    def test_api_contract_validation_and_conflict(self):
        self.annotations.initialize()
        client = self.client()
        endpoint = f"/api/found-items/{self.first}/annotation"
        self.assertEqual(client.get("/api/annotation-options").json(), OPTIONS)
        self.assertEqual(client.get(endpoint).json()["revision"], 0)
        body = {"annotation": LABEL, "status": "draft", "expected_revision": 0}
        saved = client.put(endpoint, json=body, headers={"Origin": "http://127.0.0.1:8001", "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["revision"], 1)
        stale = client.put(endpoint, json=body)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["detail"]["current_revision"], 1)
        self.assertEqual(client.put(endpoint, json={**body, "expected_revision": True}).status_code, 422)
        self.assertEqual(client.put(endpoint, json={**body, "model": "forged"}).status_code, 422)
        self.assertEqual(client.put(endpoint, json={**body, "annotation": {**LABEL, "color": "invalid"}}).status_code, 422)
        self.assertEqual(client.get("/api/found-items?annotation_status=draft").json()["total"], 1)
        self.assertEqual(client.get("/api/found-items?annotation_status=invalid").status_code, 422)
        self.assertEqual(client.get(f"/api/found-items/{self.first}").json()["annotation_status"], "draft")
        self.assertEqual(client.get("/api/annotation-stats").json(), {"total": 1, "pending": 0, "draft": 1, "reviewed": 0})
        self.assertEqual(client.get("/api/found-items/999/annotation").status_code, 404)

    def test_api_metadata_edits_preserve_readonly_migration_values(self):
        self.annotations.initialize()
        self.annotations.save(self.first, LABEL, review_metadata={**METADATA, "original_color": "검정"})
        client = self.client()
        endpoint = f"/api/found-items/{self.first}/annotation"
        body = {"annotation": LABEL, "status": "draft", "expected_revision": 1,
                "review_metadata": {"image_quality": "흐릿함"}}
        response = client.put(endpoint, json=body)
        self.assertEqual(response.status_code, 200)
        metadata = response.json()["review_metadata"]
        self.assertEqual(metadata, {**METADATA, "image_quality": "흐릿함", "original_color": "검정"})
        self.assertEqual(json.loads(self.history()[-1]["review_metadata_json"]), metadata)
        readonly = {**body, "expected_revision": 2, "review_metadata": {"original_color": "빨강"}}
        self.assertEqual(client.put(endpoint, json=readonly).status_code, 422)
        self.assertEqual(self.annotations.get(self.first)["revision"], 2)
        incomplete = {**body, "expected_revision": 2, "status": "reviewed",
                      "annotation": {**LABEL, "color": None}}
        self.assertEqual(client.put(endpoint, json=incomplete).status_code, 422)

    def test_browser_cross_origin_and_nonlocal_writes_are_rejected(self):
        self.annotations.initialize()
        endpoint = f"/api/found-items/{self.first}/annotation"
        body = {"annotation": LABEL, "status": "draft", "expected_revision": 0}
        client = self.client()
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"},
                        {"Origin": "http://127.0.0.1:8002"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Host": "evil.example"}):
            with self.subTest(headers=headers):
                self.assertEqual(client.put(endpoint, json=body, headers=headers).status_code, 403)
        remote = self.client(address="192.0.2.20")
        self.assertEqual(remote.put(endpoint, json=body).status_code, 403)
        self.assertEqual(self.annotations.get(self.first)["revision"], 0)
        self.assertEqual(self.history(), [])


if __name__ == "__main__":
    unittest.main()
