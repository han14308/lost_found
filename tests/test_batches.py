"""Batch API tests with an in-memory job queue; no model or production DB writes."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.batch_archive import read_archive


def archive_bytes(path="images/01.jpg", checksum=None, count=1):
    photo = io.BytesIO()
    Image.new("RGB", (12, 12), "blue").save(photo, "JPEG")
    photo = photo.getvalue()
    row = {"sample_id": 1, "image_path": path, "image_sha256": checksum or hashlib.sha256(photo).hexdigest(),
           "item_name": "SOURCE LABEL ONLY", "source_record": {"found_date": "2026-11-25", "found_place": "station", "organization": "office"}}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr("dataset.json", json.dumps([row] * count))
        z.writestr(path, photo)
    return stream.getvalue()


class ArchiveTests(unittest.TestCase):
    def test_archive_keeps_source_labels_out_of_model_input(self):
        batch_id, rows = read_archive(archive_bytes())
        self.assertEqual(len(batch_id), 24)
        self.assertEqual(rows[0]["source"]["item_name"], "SOURCE LABEL ONLY")
        self.assertNotIn("SOURCE LABEL ONLY", json.dumps(rows[0]["report"]))

    def test_traversal_rejected(self):
        with self.assertRaises(ValueError):
            read_archive(archive_bytes("../escape.jpg"))

    def test_checksum_rejected(self):
        with self.assertRaises(ValueError):
            read_archive(archive_bytes(checksum="wrong"))

    def test_duplicate_sample_rejected(self):
        with self.assertRaises(ValueError):
            read_archive(archive_bytes(count=2))


class BatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = types.ModuleType("app.jobs")
        cls.fake.JOBS = {}
        cls.fake.MAX_WAITING = 100
        cls.fake.update = lambda tid, **fields: cls.fake.JOBS[tid].update(fields)
        cls.calls = []

        def submit(tid, state, **meta):
            cls.calls.append((tid, state))
            cls.fake.JOBS.setdefault(tid, {"thread_id": tid, "created": 1, "history": []}).update(meta, status="queued")
        cls.fake.submit = submit
        cls.fake.add_history = lambda tid, data: cls.fake.JOBS[tid]["history"].append(data)
        cls.module_patch = patch.dict(sys.modules, {"app.jobs": cls.fake})
        cls.module_patch.start()
        from app.routes import batches, drafts
        cls.batches, cls.drafts = batches, drafts
        cls.jobs_patches = [patch.object(batches, "jobs", cls.fake), patch.object(drafts, "jobs", cls.fake)]
        for p in cls.jobs_patches:
            p.start()
        app = FastAPI()
        app.include_router(batches.router)
        app.include_router(drafts.router)
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        for p in reversed(cls.jobs_patches):
            p.stop()
        cls.module_patch.stop()

    def setUp(self):
        self.fake.JOBS.clear()
        self.calls.clear()
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        # Only batch-upload paths are redirected; source tree and real uploads stay untouched.
        self.path_patch = patch.object(self.batches, "Path", side_effect=lambda p: root if p == "uploads" else Path(p))
        self.path_patch.start()

    def tearDown(self):
        self.path_patch.stop()
        self.temp.cleanup()

    def upload(self):
        response = self.client.post("/api/batches", files={"archive": ("photos.zip", archive_bytes(), "application/zip")})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["batch_id"], self.calls[-1][0]

    def test_import_idempotent_and_scoped(self):
        batch, tid = self.upload()
        self.upload()
        self.assertEqual(len(self.calls), 1)
        data = self.client.get(f"/api/batches/{batch}").json()
        self.assertEqual([i["thread_id"] for i in data["items"]], [tid])
        self.assertEqual(self.client.get("/api/batches/missing").status_code, 404)

    def test_saved_edit_is_not_publish_and_bulk_uses_it(self):
        batch, tid = self.upload()
        self.fake.JOBS[tid]["status"] = "waiting_approval"
        edit = {"action": "수정후승인", "item_name": "corrected", "public": {"shape": "round"}, "verify": {}}
        response = self.client.put(f"/api/batches/{batch}/items/{tid}/edit", json=edit)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.fake.JOBS[tid]["status"], "waiting_approval")
        response = self.client.post(f"/api/batches/{batch}/decisions", json={"thread_ids": [tid,tid], "action": "승인"})
        self.assertTrue(response.json()["results"][0]["ok"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1][1].resume["item_name"], "corrected")
        self.assertEqual(self.calls[-1][1].resume["action"], "수정후승인")
        self.assertIsNone(self.fake.JOBS[tid]["review_edit"])

    def test_double_approval_and_cross_batch_rejected(self):
        batch, tid = self.upload()
        self.fake.JOBS[tid]["status"] = "waiting_approval"
        request = {"thread_ids": [tid], "action": "승인"}
        wrong = self.client.post("/api/batches/wrong/decisions", json=request)
        self.assertFalse(wrong.json()["results"][0]["ok"])
        self.client.post(f"/api/batches/{batch}/decisions", json=request)
        again = self.client.post(f"/api/batches/{batch}/decisions", json=request)
        self.assertFalse(again.json()["results"][0]["ok"])
        self.assertEqual(len(self.calls), 2)

    def test_bulk_partial_results_and_revision_comment(self):
        batch, tid = self.upload()
        self.fake.JOBS[tid]["status"] = "waiting_approval"
        missing_comment = self.client.post(f"/api/batches/{batch}/decisions", json={"thread_ids": [tid], "action": "수정요청"})
        self.assertEqual(missing_comment.status_code, 422)
        response = self.client.post(f"/api/batches/{batch}/decisions", json={"thread_ids": [tid,"missing"], "action": "폐기"})
        self.assertEqual([r["ok"] for r in response.json()["results"]], [True,False])

    def test_edit_reset_and_edit_after_queue_rejected(self):
        batch, tid = self.upload()
        url = f"/api/batches/{batch}/items/{tid}/edit"
        self.assertEqual(self.client.put(url, json={"action":"수정후승인"}).status_code, 409)
        self.fake.JOBS[tid]["status"] = "waiting_approval"
        self.client.put(url, json={"action":"수정후승인"})
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertIsNone(self.fake.JOBS[tid]["review_edit"])


if __name__ == "__main__":
    unittest.main()
