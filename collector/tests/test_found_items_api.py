"""수집 DB 전용 API: 외부 API 키 없이 조회와 이미지 접근을 검증한다."""

import base64
import hashlib
import io
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from lostfound_collector.api import create_router
from lostfound_collector.storage import initialize_db


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0WQAAAAASUVORK5CYII="
)


class FoundItemsAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = Path(self.temp.name) / "data"
        self.db_path = self.data_dir / "found.sqlite3"
        self.store = initialize_db(self.db_path)
        app = FastAPI()
        app.include_router(create_router(self.db_path))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def add_item(self, atc_id="F202611260001", **changes):
        photo_path = self.data_dir / "photos" / f"{atc_id}.png"
        photo_path.parent.mkdir(exist_ok=True)
        photo_path.write_bytes(PNG)
        return self.store.upsert({
            "source": "lost112", "atc_id": atc_id, "fd_sn": "1",
            "item_name": "검정 지갑", "found_date": "2026-11-26",
            "image_url": f"https://example.com/{atc_id}.png",
            "image_path": photo_path.relative_to(self.data_dir).as_posix(),
            "image_sha256": hashlib.sha256(PNG).hexdigest(),
            "image_width": 1, "image_height": 1, **changes,
        })

    def test_list_paginates_and_links_photos(self):
        self.add_item("OLD", found_date="2026-11-24")
        middle_id = self.add_item("MIDDLE", found_date="2026-11-25")
        self.add_item("LATEST")
        response = self.client.get("/api/found-items", params={"limit": 1, "offset": 1})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual((body["total"], body["limit"], body["offset"]), (3, 1, 1))
        self.assertEqual(len(body["items"]), 1)
        self.assertEqual(body["items"][0]["id"], middle_id)
        self.assertEqual(body["items"][0]["photo_url"], f"/api/found-items/{middle_id}/image")
        self.assertEqual(body["items"][0]["thumbnail_url"], f"/api/found-items/{middle_id}/thumbnail")
        self.assertEqual(self.client.get("/api/found-items?offset=100").json()["items"], [])

    def test_invalid_pagination_returns_422(self):
        for query in ("limit=0", "limit=101", "limit=invalid", "offset=-1", "offset=1.5", "sort=invalid"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"/api/found-items?{query}").status_code, 422)

    def test_detail_and_missing_item(self):
        item_id = self.add_item()
        response = self.client.get(f"/api/found-items/{item_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["item_name"], "검정 지갑")
        self.assertEqual(response.json()["photo_url"], f"/api/found-items/{item_id}/image")
        self.assertEqual(response.json()["thumbnail_url"], f"/api/found-items/{item_id}/thumbnail")
        self.assertEqual(self.client.get(f"/api/found-items/{item_id + 1}").status_code, 404)
        self.assertEqual(self.client.get("/api/found-items/not-an-integer").status_code, 422)

    def test_photo_serves_exact_file_and_missing_file_is_404(self):
        item_id = self.add_item()
        response = self.client.get(f"/api/found-items/{item_id}/image")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.content, PNG)
        (self.data_dir / self.store.get(item_id)["image_path"]).unlink()
        self.assertEqual(self.client.get(f"/api/found-items/{item_id}/image").status_code, 404)
        self.assertEqual(self.client.get(f"/api/found-items/{item_id + 1}/image").status_code, 404)

    def test_even_manually_tampered_db_cannot_serve_outside_data_directory(self):
        item_id = self.add_item()
        outside = Path(self.temp.name) / "outside.png"
        outside.write_bytes(PNG)
        # Bypass storage validation to exercise the HTTP endpoint's own boundary.
        for image_path in ("../outside.png", str(outside.resolve())):
            with self.subTest(image_path=image_path):
                with closing(sqlite3.connect(self.db_path)) as connection:
                    with connection:
                        connection.execute(
                            "UPDATE found_items SET image_path = ? WHERE id = ?", (image_path, item_id),
                        )
                response = self.client.get(f"/api/found-items/{item_id}/image")
                self.assertEqual(response.status_code, 404)
                self.assertNotEqual(response.content, PNG)
                self.assertEqual(self.client.get(f"/api/found-items/{item_id}/thumbnail").status_code, 404)

    def test_missing_database_is_empty_without_creating_a_file(self):
        missing = self.data_dir / "not-created.sqlite3"
        app = FastAPI()
        app.include_router(create_router(missing))
        with TestClient(app) as client:
            response = client.get("/api/found-items?limit=3&offset=2")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"items": [], "total": 0, "limit": 3, "offset": 2})
            self.assertEqual(client.get("/api/found-items/1").status_code, 404)
            self.assertEqual(client.get("/api/found-items/1/image").status_code, 404)
            self.assertEqual(client.get("/api/found-items/1/thumbnail").status_code, 404)
            self.assertEqual(client.get("/api/found-items/stats").json(),
                             {"total": 0, "categories": [], "latest_fetched_at": None})
        self.assertFalse(missing.exists())

    def test_catalog_app_only_allows_annotation_writes(self):
        from lostfound_collector.catalog import app

        methods = app.openapi()["paths"]
        self.assertEqual(set(methods), {
            "/api/found-items", "/api/found-items/{item_id}", "/api/found-items/{item_id}/image",
            "/api/found-items/stats", "/api/found-items/{item_id}/thumbnail",
            "/api/annotation-options", "/api/annotation-stats",
            "/api/found-items/{item_id}/annotation",
        })
        for path, value in methods.items():
            self.assertEqual(set(value), {"get", "put"} if path.endswith("/annotation") else {"get"})

    def test_search_category_sort_and_stats(self):
        first = self.add_item("OLD", category="지갑", item_name="A 100%_지갑", found_date="2026-01-01",
                              fetched_at="2026-11-25T00:00:00+00:00")
        second = self.add_item("NEW", category="지갑", item_name="B 지갑", found_date="2026-11-01",
                               fetched_at="2026-11-26T00:00:00+00:00")
        self.add_item("BAG", category="가방", item_name="C 가방", fetched_at="2026-11-24T00:00:00+00:00")
        response = self.client.get("/api/found-items", params={"q": "지갑", "category": "지갑", "limit": 1})
        self.assertEqual(response.json()["total"], 2)
        self.assertEqual(response.json()["items"][0]["id"], second)
        for sort in ("oldest", "name"):
            response = self.client.get("/api/found-items", params={"category": "지갑", "sort": sort})
            self.assertEqual(response.json()["items"][0]["id"], first)
        self.assertEqual(self.client.get("/api/found-items", params={"q": "%_"}).json()["total"], 1)
        self.assertEqual(self.client.get("/api/found-items", params={"q": "", "category": ""}).json()["total"], 3)
        self.assertEqual(self.client.get("/api/found-items", params={"q": "없음"}).json()["items"], [])
        self.assertEqual(self.client.get("/api/found-items/stats").json(), {
            "total": 3, "categories": [{"name": "지갑", "count": 2}, {"name": "가방", "count": 1}],
            "latest_fetched_at": "2026-11-26T00:00:00+00:00",
        })

    def set_image(self, item_id, size=(1200, 900), orientation=None):
        record = self.store.get(item_id)
        output = io.BytesIO()
        with Image.new("RGB", size, "#2055a0") as image:
            if orientation:
                exif = image.getexif()
                exif[274] = orientation
                image.save(output, format="JPEG", exif=exif)
            else:
                image.save(output, format="PNG")
        content = output.getvalue()
        path = self.data_dir / record["image_path"]
        path.write_bytes(content)
        self.store.upsert({**record, "image_sha256": hashlib.sha256(content).hexdigest(),
                           "image_width": size[0], "image_height": size[1]})
        return path, content

    def test_thumbnail_is_bounded_decodable_cached_and_original_untouched(self):
        item_id = self.add_item()
        original, content = self.set_image(item_id)
        response = self.client.get(f"/api/found-items/{item_id}/thumbnail")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/webp")
        with Image.open(io.BytesIO(response.content)) as preview:
            self.assertEqual(preview.size, (640, 480))
            self.assertEqual(preview.format, "WEBP")
            preview.load()
        self.assertEqual(original.read_bytes(), content)
        cached = list((self.data_dir / "thumbnails").glob("*.webp"))
        self.assertEqual(len(cached), 1)
        self.assertIn(hashlib.sha256(content).hexdigest(), cached[0].name)
        self.assertEqual(list((self.data_dir / "thumbnails").glob("*.tmp")), [])
        with patch("lostfound_collector.api.Image.open", side_effect=AssertionError("cache was not used")):
            repeated = self.client.get(f"/api/found-items/{item_id}/thumbnail")
        self.assertEqual(repeated.content, response.content)

    def test_thumbnail_transposes_exif_and_preserves_aspect_ratio(self):
        item_id = self.add_item()
        original, content = self.set_image(item_id, size=(1200, 600), orientation=6)
        response = self.client.get(f"/api/found-items/{item_id}/thumbnail")
        self.assertEqual(response.status_code, 200)
        with Image.open(io.BytesIO(response.content)) as preview:
            self.assertEqual(preview.size, (240, 480))
        self.assertEqual(original.read_bytes(), content)

    def test_broken_thumbnail_input_is_404(self):
        item_id = self.add_item()
        original = self.data_dir / self.store.get(item_id)["image_path"]
        original.write_bytes(b"broken image")
        self.assertEqual(self.client.get(f"/api/found-items/{item_id}/thumbnail").status_code, 404)
        original.unlink()
        self.assertEqual(self.client.get(f"/api/found-items/{item_id}/thumbnail").status_code, 404)

    def test_thumbnail_hash_cannot_escape_cache(self):
        item_id = self.add_item()
        self.set_image(item_id)
        with closing(sqlite3.connect(self.db_path)) as connection:
            with connection:
                connection.execute("UPDATE found_items SET image_sha256 = ? WHERE id = ?", ("../" * 21 + "x", item_id))
        self.assertEqual(self.client.get(f"/api/found-items/{item_id}/thumbnail").status_code, 404)

    def test_thumbnail_cache_directory_cannot_escape_data(self):
        item_id = self.add_item()
        self.set_image(item_id)
        outside = Path(self.temp.name) / "outside-cache"
        outside.mkdir()
        try:
            (self.data_dir / "thumbnails").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Directory symlinks are not available on this host")
        self.assertEqual(self.client.get(f"/api/found-items/{item_id}/thumbnail").status_code, 404)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
