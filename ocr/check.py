"""Offline preflight for photo masking; does not download or initialize models."""
import importlib.util

from ocr.mask import FACE_MODEL, MODELS


def main():
    missing = []
    for package in ("cv2", "easyocr", "numpy", "PIL"):
        present = importlib.util.find_spec(package) is not None
        print(f"{'OK' if present else 'MISSING'} package: {package}")
        if not present:
            missing.append(package)
    present = FACE_MODEL.is_file()
    print(f"{'OK' if present else 'MISSING'} face model: {FACE_MODEL}")
    if not present:
        missing.append(str(FACE_MODEL))
    for name in ("craft_mlt_25k.pth", "korean_g2.pth"):
        path = MODELS / "easyocr" / name
        print(f"{'LOCAL' if path.is_file() else 'DOWNLOAD ON FIRST USE'} OCR model: {path}")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
