"""팀에서 확정한 사진 판독 공통 8필드. 분류와 색상만 저장소 상수를 따른다."""
from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

from lostfound_collector.repo_contract import (
    SCHEMA_DIR, load_repository_contract, validate_review_metadata as legacy_metadata,
)

SCHEMA_VERSION = "4.0"
ANNOTATION_FIELDS = (
    "category", "sub_category", "item_name", "brand", "material_shape", "color",
    "distinctive_features", "has_personal_info",
)
FREE_FIELDS = ("item_name", "brand", "material_shape", "distinctive_features")


def load_common_contract():
    source = load_repository_contract()
    return {
        "schema_version": SCHEMA_VERSION,
        "fields": list(ANNOTATION_FIELDS),
        "categories": source["categories"], "colors": source["colors"],
        "personal_info_values": ["있음", "없음"],
        "source": {**source["source"], "item_shape": "team-common-eight-fields",
                   "scope": "CATEGORIES and COLORS; fields approved by user"},
    }


def validate_annotation(annotation, options=None, require_complete=False):
    options = options if options is not None else load_common_contract()
    if not isinstance(annotation, dict) or set(annotation) != set(ANNOTATION_FIELDS):
        raise ValueError("판독 결과는 공통 8개 필드만 포함해야 합니다.")
    categories = {group["major_name"]: [minor["minor_name"] for minor in group["minors"]]
                  for group in options["categories"]}
    result = dict(annotation)
    for field, allowed in (("category", categories), ("color", options["colors"])):
        value = result[field]
        if value is None and not require_complete:
            continue
        if not isinstance(value, str) or value not in allowed:
            raise ValueError(f"{field}는 허용 목록에서 선택해야 합니다.")
    sub = result["sub_category"]
    if sub is None and not require_complete:
        pass
    elif not isinstance(sub, str) or sub not in categories.get(result["category"], []):
        raise ValueError("소분류는 선택한 대분류의 허용값이어야 합니다.")
    if result["category"] is None and sub is not None:
        raise ValueError("대분류 미확정 초안의 소분류는 null이어야 합니다.")
    for field in FREE_FIELDS:
        value = result[field]
        limit = 200 if field == "item_name" else 4000
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError(f"{field}는 비어 있지 않은 {limit}자 이하 문자열이어야 합니다.")
        result[field] = value.strip()
    if result["has_personal_info"] not in ("있음", "없음"):
        raise ValueError("개인정보 포함 여부는 '있음' 또는 '없음'이어야 합니다.")
    return result


def validate_review_metadata(metadata):
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise ValueError("검수 보조 정보는 객체여야 합니다.")
    extra_keys = {"visual_review_notes", "visual_review_method", "visual_review_at"}
    extra = {key: value for key, value in metadata.items() if key in extra_keys}
    result = legacy_metadata({key: value for key, value in metadata.items() if key not in extra_keys})
    notes = extra.get("visual_review_notes", [])
    if not isinstance(notes, list) or any(not isinstance(note, str) or len(note) > 1000 for note in notes):
        raise ValueError("판독 메모는 문자열 배열이어야 합니다.")
    for key in ("visual_review_method", "visual_review_at"):
        if key in extra and (not isinstance(extra[key], str) or len(extra[key]) > 200):
            raise ValueError("판독 기록은 문자열이어야 합니다.")
    return {**result, **extra}


def annotation_schema(options=None, *, draft=False):
    options = options if options is not None else load_common_contract()
    groups = options["categories"]
    properties = {
        "category": {"enum": [group["major_name"] for group in groups] + ([None] if draft else [])},
        "sub_category": {"type": ["string", "null"] if draft else "string"},
        "color": {"enum": options["colors"] + ([None] if draft else [])},
        "has_personal_info": {"enum": ["있음", "없음"]},
        **{field: {"type": "string", "minLength": 1, "pattern": r"\S",
                   "maxLength": 200 if field == "item_name" else 4000} for field in FREE_FIELDS},
    }
    conditions = [{"if": {"properties": {"category": {"const": group["major_name"]}}},
                   "then": {"properties": {"sub_category": {
                       "enum": [minor["minor_name"] for minor in group["minors"]] + ([None] if draft else [])}}}}
                  for group in groups]
    if draft:
        conditions.append({"if": {"properties": {"category": {"const": None}}},
                           "then": {"properties": {"sub_category": {"const": None}}}})
    return {"$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": f"공통 8필드 {'초안' if draft else '최종'} v{SCHEMA_VERSION}",
            "type": "object", "additionalProperties": False, "required": list(ANNOTATION_FIELDS),
            "properties": properties, "allOf": conditions, "x-contract-source": options["source"]}


def write_schema_artifacts(schema_dir=SCHEMA_DIR):
    schema_dir = Path(schema_dir)
    schema_dir.mkdir(parents=True, exist_ok=True)
    old = schema_dir / "label_options.json"
    if old.exists():
        version = json.loads(old.read_text(encoding="utf-8-sig")).get("schema_version", "unknown")
        if version != SCHEMA_VERSION:
            backup = schema_dir.parent / "data" / "backups" / f"schema-v{version}"
            backup.mkdir(parents=True, exist_ok=True)
            for path in schema_dir.iterdir():
                if path.is_file() and not (backup / path.name).exists():
                    shutil.copy2(path, backup / path.name)
    options = load_common_contract()
    artifacts = {"label_options.json": options,
                 "taxonomy.json": {"version": SCHEMA_VERSION, "source": options["source"],
                                   "categories": options["categories"]},
                 "visual_annotation.schema.json": annotation_schema(options),
                 "draft_annotation.schema.json": annotation_schema(options, draft=True),
                 "example_annotation.json": {"category": "가방", "sub_category": "가방",
                    "item_name": "백팩", "brand": "확인 불가", "material_shape": "백팩 형태",
                    "color": "블랙(검정)색", "distinctive_features": "앞면에 별 모양 스티커",
                    "has_personal_info": "없음"}}
    for name, value in artifacts.items():
        (schema_dir / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (schema_dir / "categories.csv").open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["major_name", "minor_name"])
        writer.writerows((group["major_name"], minor["minor_name"])
                         for group in options["categories"] for minor in group["minors"])
    return {"schema_version": SCHEMA_VERSION, "fields": list(ANNOTATION_FIELDS),
            "categories": len(options["categories"]), "colors": len(options["colors"])}


if __name__ == "__main__":
    print(json.dumps(write_schema_artifacts(), ensure_ascii=False))
