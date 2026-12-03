"""선별 검수용 9필드 계약. 기존 8필드의 재질/형태만 두 필드로 나눈다."""
from __future__ import annotations

from copy import deepcopy

from lostfound_collector.common_contract import (
    annotation_schema as common_annotation_schema,
    load_common_contract,
    validate_annotation as validate_common_annotation,
)

SCHEMA_VERSION = "5.0"
ANNOTATION_FIELDS = (
    "category", "sub_category", "item_name", "brand", "material", "shape", "color",
    "distinctive_features", "has_personal_info",
)
FREE_FIELDS = ("item_name", "brand", "material", "shape", "distinctive_features")


def load_split_contract():
    options = load_common_contract()
    return {**options, "schema_version": SCHEMA_VERSION, "fields": list(ANNOTATION_FIELDS),
            "source": {**options["source"], "item_shape": "team-common-nine-fields"}}


def validate_annotation(annotation, options=None, require_complete=False):
    options = options if options is not None else load_split_contract()
    if not isinstance(annotation, dict) or set(annotation) != set(ANNOTATION_FIELDS):
        raise ValueError("판독 결과는 재질·형태를 분리한 공통 9개 필드만 포함해야 합니다.")
    split_values = {}
    for field in ("material", "shape"):
        value = annotation[field]
        if not isinstance(value, str) or not value.strip() or len(value) > 4000:
            raise ValueError(f"{field}는 비어 있지 않은 4000자 이하 문자열이어야 합니다.")
        split_values[field] = value.strip()
    # 공통 분류·색상·개인정보 규칙은 v4와 동일하게 유지한다. 이 내부 대체값은 반환하지 않는다.
    common = {key: value for key, value in annotation.items() if key not in split_values}
    common["material_shape"] = "확인 불가"
    common = validate_common_annotation(common, options, require_complete=require_complete)
    return {field: split_values[field] if field in split_values else common[field]
            for field in ANNOTATION_FIELDS}


def annotation_schema(options=None, *, draft=False):
    options = options if options is not None else load_split_contract()
    schema = common_annotation_schema(options, draft=draft)
    free_text = schema["properties"].pop("material_shape")
    schema["properties"]["material"] = deepcopy(free_text)
    schema["properties"]["shape"] = deepcopy(free_text)
    schema["required"] = list(ANNOTATION_FIELDS)
    schema["title"] = f"공통 9필드 {'초안' if draft else '최종'} v{SCHEMA_VERSION}"
    return schema
