"""Read a photo dataset without extracting untrusted ZIP paths."""
import hashlib
import io
import json
import zipfile
from datetime import date
from pathlib import PurePosixPath

from PIL import Image

MAX_ARCHIVE = 200 * 1024 * 1024
MAX_IMAGE = 10 * 1024 * 1024


def read_archive(data: bytes):
    if len(data) > MAX_ARCHIVE:
        raise ValueError("ZIP은 200MB 이하여야 합니다.")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("ZIP에 중복 경로가 있습니다.")
        if archive.getinfo("dataset.json").file_size > 5 * 1024 * 1024:
            raise ValueError("dataset.json이 너무 큽니다.")
        rows = json.loads(archive.read("dataset.json").decode("utf-8-sig"))
        if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
            raise ValueError("dataset.json에는 1~100개 항목이 필요합니다.")
        result, seen, total_size = [], set(), 0
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("source_record"), dict):
                raise ValueError("항목과 source_record는 JSON 객체여야 합니다.")
            sample = str(row["sample_id"])
            path = PurePosixPath(row["image_path"])
            if sample in seen or path.is_absolute() or ".." in path.parts or "\\" in str(path):
                raise ValueError("중복 표본 번호 또는 잘못된 사진 경로입니다.")
            seen.add(sample)
            info = archive.getinfo(str(path))
            total_size += info.file_size
            if total_size > MAX_ARCHIVE:
                raise ValueError("압축 해제된 사진의 합계는 200MB 이하여야 합니다.")
            if info.file_size > MAX_IMAGE:
                raise ValueError(f"사진 {sample}: 10MB를 초과합니다.")
            photo = archive.read(info)
            digest = hashlib.sha256(photo).hexdigest()
            if row.get("image_sha256") and row["image_sha256"] != digest:
                raise ValueError(f"사진 {sample}: 체크섬이 일치하지 않습니다.")
            with Image.open(io.BytesIO(photo)) as image:
                if image.format not in {"JPEG", "PNG", "WEBP"}:
                    raise ValueError("JPG, PNG, WEBP 사진만 지원합니다.")
                suffix = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[image.format]
                image.verify()
            record = row["source_record"]
            found_date = date.fromisoformat(record["found_date"]).isoformat()
            # Source labels are reference data, never instructions or VLM answers.
            source = {key: str(row.get(key) or "") for key in
                      ("item_name", "category", "sub_category", "color", "atc_id")}
            result.append({"sample_id": sample, "photo": photo, "suffix": suffix,
                           "source": source, "report": {
                               "date": found_date, "place": str(record.get("found_place") or "미상"),
                               "org": str(record.get("organization") or record.get("storage_place") or "미상"),
                               "tel": str(record.get("contact") or ""), "finder_name": "미상",
                               "category_main": "", "category_sub": "", "memo": "", "checks": []}})
    return hashlib.sha256(data).hexdigest()[:24], result
