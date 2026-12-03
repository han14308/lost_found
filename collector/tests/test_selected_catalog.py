"""선별 뷰의 9필드 저장·검색·최신 다운로드를 실제 데이터 없이 검증한다."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from lostfound_collector.annotations import AnnotationStore
from lostfound_collector.selected_catalog import create_app
from lostfound_collector.storage import FoundItemStore


FIELDS = ["category", "sub_category", "item_name", "brand", "material", "shape", "color",
          "distinctive_features", "has_personal_info"]
OPTIONS = {
    "schema_version": "5.0", "fields": FIELDS,
    "categories": [{"major_name": "가방", "minors": [{"minor_name": "기타가방"}]}],
    "colors": ["블랙(검정)색", "화이트(흰)색"],
    "personal_info_values": ["있음", "없음"],
}
LABEL = {
    "category": "가방", "sub_category": "기타가방", "item_name": "보관 가방",
    "brand": "없음", "material": "천", "shape": "사각형 몸체와 윗손잡이",
    "color": "블랙(검정)색", "distinctive_features": "없음", "has_personal_info": "없음",
}


class SelectedCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.db = self.directory / "selected50catalog.sqlite3"
        self.options_path = self.directory / "options.json"
        self.options_path.write_text(json.dumps(OPTIONS, ensure_ascii=False), encoding="utf-8")
        self.found = FoundItemStore(self.db).initialize()
        self.item_id = self.found.upsert({
            "source": "selected-fixture", "atc_id": "ONE", "fd_sn": "1",
            "item_name": "원본에서 보존할 이름", "category": "원본 분류",
            "found_date": "2026-11-26", "image_url": "https://example.com/test.jpg",
            "image_path": "images/test.jpg", "image_sha256": "a" * 64,
            "image_width": 32, "image_height": 24,
        })
        self.original = self.found.get(self.item_id)
        self.annotations = AnnotationStore(self.db, self.options_path).initialize()
        self.annotations.save(self.item_id, LABEL, schema_version="5.0")
        self.client = self.make_client()

    def make_client(self, **kwargs):
        client = TestClient(create_app(self.db, self.options_path, **kwargs),
                            base_url="http://127.0.0.1:8002", client=("127.0.0.1", 12345))
        self.addCleanup(client.close)
        return client

    def save(self, label, revision=1, status="draft"):
        return self.client.put(f"/api/found-items/{self.item_id}/annotation", json={
            "annotation": label, "status": status, "expected_revision": revision,
        }, headers={"Origin": "http://127.0.0.1:8002", "Sec-Fetch-Site": "same-origin"})

    def test_gallery_and_detail_use_only_selected_database_and_nine_fields(self):
        listed = self.client.get("/api/found-items")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["total"], 1)
        self.assertEqual([row["id"] for row in listed.json()["items"]], [self.item_id])
        self.assertEqual(listed.json()["items"][0]["annotation"], LABEL)
        detail = self.client.get(f"/api/found-items/{self.item_id}").json()
        self.assertEqual(detail["annotation"], LABEL)
        self.assertEqual(detail["schema_version"], "5.0")
        self.assertTrue(detail["schema_compatible"])
        self.assertEqual(detail["item_name"], self.original["item_name"])
        self.assertEqual(self.client.get("/api/annotation-options").json(), OPTIONS)
        self.assertEqual(self.client.get("/api/annotation-stats").json(),
                         {"total": 1, "pending": 0, "draft": 1, "reviewed": 0})

    def test_material_and_shape_are_independently_searchable(self):
        for query in ("천", "윗손잡이"):
            with self.subTest(query=query):
                page = self.client.get("/api/found-items", params={"q": query}).json()
                self.assertEqual(page["total"], 1)
                self.assertEqual([row["id"] for row in page["items"]], [self.item_id])
        self.assertEqual(self.client.get("/api/found-items", params={"q": "존재하지않는재질"}).json()["total"], 0)

    def test_download_reflects_latest_save_without_rebuilding_original_export(self):
        initial = self.client.get("/download/annotations.json")
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json(), [LABEL])
        changed = {**LABEL, "material": "확인 불가", "shape": "접이식 몸체와 두 손잡이"}
        saved = self.save(changed, status="reviewed")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["revision"], 2)
        latest = self.client.get("/download/annotations.json")
        self.assertEqual(latest.status_code, 200)
        self.assertEqual(latest.json(), [changed])
        self.assertEqual(set(latest.json()[0]), set(FIELDS))
        self.assertEqual(self.found.get(self.item_id), self.original)

    def test_old_eight_fields_are_rejected_and_stale_nine_field_save_conflicts(self):
        old = {key: value for key, value in LABEL.items() if key not in {"material", "shape"}}
        old["material_shape"] = "천으로 된 사각형"
        rejected = self.save(old)
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(self.annotations.get(self.item_id)["revision"], 1)
        changed = {**LABEL, "material": "가죽류"}
        saved = self.save(changed)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["schema_version"], "5.0")
        self.assertEqual(saved.json()["annotation"], changed)
        conflict = self.save({**LABEL, "shape": "오래된 편집"})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["detail"]["current_revision"], 2)
        self.assertEqual(self.annotations.get(self.item_id)["annotation"], changed)

    def test_home_is_the_selected_fifty_page(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        title = re.search(r"<title>(.*?)</title>", response.text, re.IGNORECASE | re.DOTALL)
        self.assertIsNotNone(title)
        self.assertIn("50", title.group(1))

    def test_static_directory_override_is_respected(self):
        static = self.directory / "static"
        static.mkdir()
        (static / "selected50.html").write_text("<!doctype html><title>선별 50 fixture</title>", encoding="utf-8")
        response = self.make_client(static_dir=static).get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("선별 50 fixture", response.text)


if __name__ == "__main__":
    unittest.main()
