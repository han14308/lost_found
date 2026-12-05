"""웹 화면과 정적 자산이 DB/API와 함께 제공되는지 확인한다."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from lostfound_collector.catalog import create_app


class CatalogWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = Path(self.temp.name) / "not-created.sqlite3"
        self.client = TestClient(create_app(self.db_path))
        self.addCleanup(self.client.close)

    def test_gallery_and_assets_are_served(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("습득물 아카이브", response.text)
        for asset in ("/assets/styles.css", "/assets/app.js"):
            self.assertIn(asset, response.text)
            asset_response = self.client.get(asset)
            self.assertEqual(asset_response.status_code, 200)
            self.assertGreater(len(asset_response.content), 100)

    def test_only_static_assets_are_public(self):
        for path in ("/.env", "/assets/.env", "/data/lost_found.sqlite3", "/lostfound_collector/storage.py"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_empty_gallery_api_does_not_create_database(self):
        response = self.client.get("/api/found-items")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total"], 0)
        self.assertFalse(self.db_path.exists())


if __name__ == "__main__":
    unittest.main()
