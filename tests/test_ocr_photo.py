"""Passport rules with real image IO; OCR recognition and face detection are fixtures."""
import importlib.util
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ocr import mask


@unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("cv2", "numpy", "PIL")),
                     "Image IO dependencies required")
class PhotoMaskTests(unittest.TestCase):
    def setUp(self):
        import cv2  # Load native modules before patch.dict restores sys.modules.
        from PIL import Image
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "여권 사진.png"
        exif = Image.Exif()
        exif[270] = "private source metadata"
        Image.new("RGB", (180, 130), "white").save(self.source, exif=exif)
        self.original = self.source.read_bytes()
        self.ocr = Mock()
        self.ocr.readtext.return_value = []
        self.enterContext(patch.object(mask, "reader", return_value=self.ocr))
        self.enterContext(patch.object(mask, "find_faces", return_value=[]))
        self.enterContext(patch.dict("sys.modules", {"easyocr": types.ModuleType("easyocr")}))
        model = self.root / "face.onnx"
        model.touch()
        self.enterContext(patch.object(mask, "FACE_MODEL", model))

    def test_passport_regions_on_unicode_path_are_masked_in_separate_copy(self):
        from PIL import Image
        def word(text, y):
            return ([[20, y], [120, y], [120, y + 12], [20, y + 12]], text, .99)
        self.ocr.readtext.return_value = [word("PASSPORT", 8), word("M123A4567", 35),
                                         word("HONG", 65), word("PMKORHONG<<GILSOON", 95)]
        out, regions = mask.mask_photo(str(self.source), require_face_model=True)
        self.assertEqual([r["kind"] for r in regions], ["번호", "이름", "이름"])
        self.assertNotIn("M123A4567", str(regions))
        self.assertNotIn("HONG", str(regions))
        self.assertNotEqual(Path(out), self.source)
        self.assertEqual(self.source.read_bytes(), self.original)
        with Image.open(out) as photo:
            self.assertEqual(photo.format, "JPEG")
            self.assertFalse(photo.getexif())
            for y in (41, 71, 101):
                self.assertLess(max(photo.getpixel((60, y))), 10)
            self.assertGreater(min(photo.getpixel((60, 14))), 240)

    def test_no_detected_regions_still_produce_metadata_free_copy(self):
        from PIL import Image
        out, regions = mask.mask_photo(str(self.source), require_face_model=True)
        self.assertEqual(regions, [])
        self.assertNotEqual(Path(out), self.source)
        with Image.open(out) as photo:
            self.assertFalse(photo.getexif())

    def test_encode_failure_raises_instead_of_returning_original(self):
        with patch("cv2.imencode", return_value=(False, None)):
            with self.assertRaises(OSError):
                mask.mask_photo(str(self.source), require_face_model=True)
        self.assertFalse(self.source.with_name("여권 사진_masked.jpg").exists())

    def test_missing_required_face_model_stops_masking(self):
        mask.FACE_MODEL.unlink()
        with self.assertRaises(RuntimeError):
            mask.mask_photo(str(self.source), require_face_model=True)
        self.ocr.readtext.assert_not_called()
