"""Download public OCR/face weights locally. Never uploads photos."""
import hashlib
import re
from urllib.request import urlopen

from ocr.mask import FACE_MODEL, MODELS, reader

SOURCE = "https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/face_detection_yunet/"
MEDIA = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/"


def main():
    MODELS.mkdir(parents=True, exist_ok=True)
    with urlopen(SOURCE + FACE_MODEL.name, timeout=60) as response:
        pointer = response.read().decode("utf-8")
    expected = re.search(r"oid sha256:([0-9a-f]{64})", pointer)
    if expected is None:
        raise RuntimeError("공식 모델의 Git LFS 해시를 확인할 수 없습니다.")
    expected = expected.group(1)
    if not FACE_MODEL.exists() or hashlib.sha256(FACE_MODEL.read_bytes()).hexdigest() != expected:
        with urlopen(MEDIA + FACE_MODEL.name, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise RuntimeError("얼굴 모델 SHA256이 일치하지 않습니다.")
        temporary = FACE_MODEL.with_suffix(".download")
        temporary.write_bytes(data)
        temporary.replace(FACE_MODEL)
    with urlopen(SOURCE + "LICENSE", timeout=60) as response:
        (MODELS / "YuNet_LICENSE.txt").write_bytes(response.read())
    print("YuNet SHA256 verified")
    reader()  # EasyOCR checks its official model hashes and downloads if missing.
    print("Korean/English OCR ready; no photos uploaded")


if __name__ == "__main__":
    main()
