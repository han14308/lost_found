"""임시 ZIP/SQLite만 사용해 병합, 출처 보존, 안전 경계를 검증한다."""
import hashlib
import io
import json
import sqlite3
import stat
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image, PngImagePlugin

from lostfound_collector.merge_archive import MergeFailure, merge_archive
from lostfound_collector.storage import initialize_db


def picture(color="red", size=(8, 6), metadata=None):
    output = io.BytesIO()
    with Image.new("RGB", size, color) as image:
        options = {}
        if metadata:
            info = PngImagePlugin.PngInfo()
            info.add_text("Comment", metadata)
            options["pnginfo"] = info
        image.save(output, format="PNG", **options)
    return output.getvalue()


class MergeArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.db = self.data / "found.sqlite3"
        self.store = initialize_db(self.db)
        self.zip_path = self.root / "user.zip"

    def add_item(self, key, content, **changes):
        path = self.data / "images" / f"{key}.png"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
        with Image.open(io.BytesIO(content)) as image:
            width, height = image.size
        return self.store.upsert({
            "source": "police", "atc_id": key, "fd_sn": "1", "item_name": key,
            "category": "지갑", "color": "빨강", "found_date": "2026-11-26",
            "image_url": f"https://minwon24.police.go.kr/{key}.png",
            "image_path": path.relative_to(self.data).as_posix(),
            "image_sha256": hashlib.sha256(content).hexdigest(),
            "image_width": width, "image_height": height,
            "raw_json": {"atcId": key}, **changes,
        })

    def archive(self, members):
        with zipfile.ZipFile(self.zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in members:
                archive.writestr(name, content)

    def sources(self):
        with closing(sqlite3.connect(self.db)) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute("SELECT * FROM dataset_sources ORDER BY id")]

    def test_merge_exact_and_pixel_duplicates_preserves_provenance_backup_and_rerun(self):
        red, red_metadata, green, blue = picture(), picture(metadata="different metadata"), picture("green"), picture("blue")
        first = self.add_item("FIRST", red)
        alias = self.add_item("ALIAS", red_metadata, color="분홍")
        self.add_item("GREEN", green)
        self.archive([("red.png", red_metadata), ("folder/blue.png", blue), ("blue-copy.png", blue), ("readme.txt", b"notes")])
        zip_original = self.zip_path.read_bytes()
        report = merge_archive(self.zip_path, self.db)
        self.assertEqual((report["existing_before"], report["existing_rows_removed"], report["new_items"]), (3, 1, 1))
        self.assertEqual((report["duplicate_incoming_exact"], report["duplicate_incoming_reviewed"]), (2, 0))
        self.assertEqual((report["final_items"], report["final_unique_images"], report["provenance"]), (3, 3, 6))
        self.assertEqual(report["ignored_members"], ["readme.txt"])
        self.assertEqual(self.store.get(first)["color"], "빨강")
        self.assertIsNone(self.store.get(alias))
        original_alias = next(row for row in self.sources() if json.loads(row["raw_record_json"]).get("id") == alias)
        self.assertEqual(original_alias["canonical_item_id"], first)
        self.assertEqual(json.loads(original_alias["raw_record_json"])["color"], "분홍")
        manifest = json.loads(Path(report["backup_manifest"]).read_text(encoding="utf-8"))
        removed = manifest["removed_images"][0]
        self.assertTrue(removed["removed"])
        self.assertFalse((self.data / "images/ALIAS.png").exists())
        self.assertEqual((Path(report["backup"]).parent / removed["backup_path"]).read_bytes(), red_metadata)
        with closing(sqlite3.connect(report["backup"])) as backup:
            self.assertEqual(backup.execute("SELECT color FROM found_items WHERE id=?", (alias,)).fetchone()[0], "분홍")
        new = next(row for row in self.store.list_items()["items"] if row["source"] == "user_archive")
        self.assertEqual(new["item_name"], "blue")
        self.assertEqual(new["category"], "미분류")
        self.assertEqual(new["found_date"], "")
        self.assertEqual(new["raw_json"]["original_name"], "folder/blue.png")
        self.assertEqual(new["raw_json"]["archive_name"], "user.zip")
        self.assertEqual((self.data / new["image_path"]).read_bytes(), blue)
        self.assertEqual(self.zip_path.read_bytes(), zip_original)
        repeated = merge_archive(self.zip_path, self.db)
        self.assertEqual((repeated["new_items"], repeated["existing_rows_removed"], repeated["provenance"]), (0, 0, 6))
        self.assertEqual(self.store.count(), 3)
        self.assertEqual(len(list((self.data / "images").iterdir())), 3)

    def test_reviewed_resize_requires_matching_archive_and_canonical_hash(self):
        first = self.add_item("FIRST", picture())
        self.archive([("resize.png", picture(size=(16, 12)))])
        review = {"archive_sha256": hashlib.sha256(self.zip_path.read_bytes()).hexdigest(),
                  "duplicates": [{"member": "resize.png", "canonical_item_id": first,
                                  "canonical_sha256": self.store.get(first)["image_sha256"],
                                  "reason": "visually_verified_resized_copy"}]}
        review_path = self.root / "review.json"
        review_path.write_text(json.dumps({**review, "archive_sha256": "bad"}), encoding="utf-8")
        with self.assertRaises(MergeFailure):
            merge_archive(self.zip_path, self.db, review_path)
        self.assertFalse((self.data / "backups").exists())
        review_path.write_text(json.dumps(review), encoding="utf-8")
        report = merge_archive(self.zip_path, self.db, review_path)
        self.assertEqual(report["duplicate_incoming_reviewed"], 1)
        self.assertEqual(report["duplicate_incoming_exact"], 0)
        self.assertEqual((report["new_items"], report["final_items"], report["provenance"]), (0, 1, 2))
        repeated = merge_archive(self.zip_path, self.db, review_path)
        self.assertEqual(repeated["provenance"], 2)
        review["duplicates"][0]["canonical_sha256"] = "b" * 64
        review_path.write_text(json.dumps(review), encoding="utf-8")
        with self.assertRaises(MergeFailure):
            merge_archive(self.zip_path, self.db, review_path)

    def test_reviewed_mapping_resolves_existing_duplicate_id(self):
        first = self.add_item("FIRST", picture())
        duplicate = self.add_item("ALIAS", picture())
        self.archive([("resize.png", picture(size=(16, 12)))])
        review = {"archive_sha256": hashlib.sha256(self.zip_path.read_bytes()).hexdigest(),
                  "duplicates": [{"member": "resize.png", "canonical_item_id": duplicate,
                                  "canonical_sha256": self.store.get(duplicate)["image_sha256"], "reason": "checked"}]}
        review_path = self.root / "review.json"
        review_path.write_text(json.dumps(review), encoding="utf-8")
        report = merge_archive(self.zip_path, self.db, review_path)
        self.assertEqual(report["members"][0]["canonical_item_id"], first)

    def test_similar_resized_photo_is_not_automatically_removed(self):
        self.add_item("FIRST", picture())
        self.archive([("resize.png", picture(size=(16, 12)))])
        report = merge_archive(self.zip_path, self.db)
        self.assertEqual(report["new_items"], 1)

    def test_unsafe_paths_and_symlinks_rejected_before_any_db_write(self):
        self.add_item("FIRST", picture())
        for name in ("../escape.png", "/absolute.png", "C:/drive.png", "folder/../../escape.png", "..\\escape.png"):
            with self.subTest(name=name):
                self.archive([(name, picture())])
                with self.assertRaises(MergeFailure):
                    merge_archive(self.zip_path, self.db)
                self.assertEqual(self.store.count(), 1)
                self.assertFalse((self.data / "backups").exists())
        link = zipfile.ZipInfo("link.png")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.archive([(link, b"../elsewhere")])
        with self.assertRaises(MergeFailure):
            merge_archive(self.zip_path, self.db)

    def test_member_limits_and_invalid_image_abort_before_backup(self):
        self.add_item("FIRST", picture())
        self.archive([("one.png", picture()), ("two.png", picture("blue"))])
        with patch("lostfound_collector.merge_archive.MAX_ARCHIVE_MEMBERS", 1):
            with self.assertRaises(MergeFailure):
                merge_archive(self.zip_path, self.db)
        with patch("lostfound_collector.merge_archive.MAX_IMAGE_BYTES", 20):
            with self.assertRaises(MergeFailure):
                merge_archive(self.zip_path, self.db)
        self.archive([("broken.png", b"not image")])
        with self.assertRaises(ValueError):
            merge_archive(self.zip_path, self.db)
        self.assertFalse((self.data / "backups").exists())

    def test_missing_or_changed_existing_image_aborts_without_mutation(self):
        first = self.add_item("FIRST", picture())
        self.archive([("blue.png", picture("blue"))])
        original = self.data / self.store.get(first)["image_path"]
        original.write_bytes(picture("green"))
        with self.assertRaises(MergeFailure):
            merge_archive(self.zip_path, self.db)
        self.assertEqual(self.store.count(), 1)
        self.assertFalse((self.data / "backups").exists())

    def test_failed_transaction_rolls_back_rows_and_keeps_existing_files(self):
        self.add_item("FIRST", picture())
        self.add_item("ALIAS", picture())
        self.archive([("blue.png", picture("blue"))])
        with patch("lostfound_collector.merge_archive.add_source", side_effect=sqlite3.OperationalError("test failure")):
            with self.assertRaises(sqlite3.Error):
                merge_archive(self.zip_path, self.db)
        self.assertEqual(self.store.count(), 2)
        self.assertTrue((self.data / "images/ALIAS.png").exists())
        self.assertEqual(len(list((self.data / "backups").glob("*/before.sqlite3"))), 1)


if __name__ == "__main__":
    unittest.main()
