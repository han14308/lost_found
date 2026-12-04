"""OpenAI/에이전트 코드를 실행하지 않고 저장소 등록 계약을 읽는다."""
from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import json
import shutil
from pathlib import Path

COLLECTOR_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = COLLECTOR_ROOT / "schema"
DEFAULT_OPTIONS_PATH = SCHEMA_DIR / "label_options.json"
DEFAULT_SOURCE_PATH = COLLECTOR_ROOT.parent / "agents" / "categories.py"
SCHEMA_VERSION = "3.0"
UNKNOWN = "확인 불가"
ANNOTATION_FIELDS = frozenset({"category", "sub_category", "item_name", "color", "features"})
CONDITIONS = ["외관 이상 없음", "흠집", "파손", "오염", "변색", "마모", "젖음"]
METADATA_STRINGS = {
    "original_color", "original_category", "original_sub_category", "original_item_name",
    "original_brand", "original_distinctive_features", "migration_source_version",
    "repository_contract_sha256", "legacy_annotation_status",
}


def load_repository_contract(source_path: Path = DEFAULT_SOURCE_PATH) -> dict:
    """네 상수의 AST literal만 읽는다. import/함수/모듈 코드는 실행하지 않는다."""
    source_path = Path(source_path)
    raw = source_path.read_bytes()
    tree = ast.parse(raw.decode("utf-8-sig"), filename=str(source_path))
    needed = {"CATEGORIES", "COLORS", "TEMPLATE", "DEFAULT_TEMPLATE"}
    constants = {}
    for statement in tree.body:
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            names, value = [statement.target.id], statement.value
        elif isinstance(statement, ast.Assign):
            names = [target.id for target in statement.targets if isinstance(target, ast.Name)]
            value = statement.value
        else:
            continue
        for name in names:
            if name in needed:
                if name in constants:
                    raise ValueError(f"등록 계약 상수 {name}가 중복 정의되었습니다.")
                constants[name] = ast.literal_eval(value)
    if set(constants) != needed:
        raise ValueError("등록 계약의 필수 상수를 찾을 수 없습니다.")
    categories, colors = constants["CATEGORIES"], constants["COLORS"]
    templates, default = constants["TEMPLATE"], constants["DEFAULT_TEMPLATE"]
    def valid_strings(values):
        return (isinstance(values, list) and values and all(isinstance(value, str) and value for value in values)
                and len(values) == len(set(values)))
    if (not isinstance(categories, dict) or not categories
            or any(not isinstance(name, str) or not valid_strings(values) for name, values in categories.items())
            or not valid_strings(colors) or not valid_strings(default) or not isinstance(templates, dict)
            or any(name not in categories or not valid_strings(values) for name, values in templates.items())):
        raise ValueError("등록 계약의 상수 형식이 올바르지 않습니다.")
    return {
        "schema_version": SCHEMA_VERSION,
        "categories": [{"major_name": name, "minors": [{"minor_name": minor} for minor in minors]}
                       for name, minors in categories.items()],
        "colors": colors,
        "templates": {name: list(templates.get(name, default)) for name in categories},
        "default_template": default,
        "appearance_conditions": CONDITIONS,
        "image_qualities": ["좋음", "흐릿함"],
        "personal_info_values": ["있음", "없음"],
        "source": {"path": "agents/categories.py", "sha256": hashlib.sha256(raw).hexdigest(),
                   "extraction": "AST literal constants only", "item_shape": "agents.nodes.registration().item"},
    }


def validate_annotation(annotation: dict, options: dict | None = None, require_complete: bool = False) -> dict:
    options = options if options is not None else load_repository_contract()
    if not isinstance(annotation, dict) or set(annotation) != ANNOTATION_FIELDS:
        raise ValueError("판독 결과는 category, sub_category, item_name, color, features 다섯 필드여야 합니다.")
    categories = {group["major_name"]: [minor["minor_name"] for minor in group["minors"]]
                  for group in options["categories"]}
    result = dict(annotation)
    category, color = result["category"], result["color"]
    if category is None:
        if require_complete:
            raise ValueError("검수 완료에는 대분류 확인이 필요합니다.")
    elif not isinstance(category, str) or category not in categories:
        raise ValueError("대분류가 저장소 CATEGORIES에 없습니다.")
    if color is None:
        if require_complete:
            raise ValueError("검수 완료에는 색상 확인이 필요합니다.")
    elif not isinstance(color, str) or color not in options["colors"]:
        raise ValueError("색상이 저장소 COLORS에 없습니다.")
    sub = result["sub_category"]
    if not isinstance(sub, str) or (sub and (category is None or sub not in categories[category])):
        raise ValueError("소분류는 선택한 대분류의 값 또는 빈 문자열이어야 합니다.")
    name = result["item_name"]
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise ValueError("물품명은 비어 있지 않은 200자 이하 문자열이어야 합니다.")
    result["item_name"] = name.strip()
    keys = options["templates"].get(category, options["default_template"])
    features = result["features"]
    if not isinstance(features, dict) or set(features) != set(keys):
        raise ValueError("features는 선택한 분류 템플릿의 항목을 정확히 포함해야 합니다.")
    if any(not isinstance(value, str) or not value.strip() or len(value) > 4000 for value in features.values()):
        raise ValueError("특징값은 문자열이어야 하며 모르면 '확인 불가'로 작성하세요.")
    result["features"] = {key: features[key].strip() for key in keys}
    return result


def validate_review_metadata(metadata: dict | None) -> dict:
    if metadata is None:
        metadata = {}
    allowed = METADATA_STRINGS | {"appearance_condition", "image_quality", "has_personal_info", "migration_issues"}
    if not isinstance(metadata, dict) or not set(metadata).issubset(allowed):
        raise ValueError("검수 보조 정보의 항목이 올바르지 않습니다.")
    result = {"appearance_condition": None, "image_quality": None, "has_personal_info": None, **metadata}
    appearance = result["appearance_condition"]
    if appearance is not None:
        if (not isinstance(appearance, list) or not appearance
                or any(not isinstance(value, str) or value not in CONDITIONS for value in appearance)
                or len(appearance) != len(set(appearance))
                or ("외관 이상 없음" in appearance and len(appearance) != 1)):
            raise ValueError("외관 상태 선택값이 올바르지 않습니다.")
        result["appearance_condition"] = list(appearance)
    for name, allowed_values in (("image_quality", ["좋음", "흐릿함"]), ("has_personal_info", ["있음", "없음"])):
        if result[name] is not None and result[name] not in allowed_values:
            raise ValueError(f"{name} 선택값이 올바르지 않습니다.")
    for key in METADATA_STRINGS & set(result):
        if result[key] is not None and (not isinstance(result[key], str) or len(result[key]) > 4000):
            raise ValueError(f"{key}는 문자열 또는 null이어야 합니다.")
    if "migration_issues" in result and (not isinstance(result["migration_issues"], list)
            or any(not isinstance(value, str) or len(value) > 1000 for value in result["migration_issues"])):
        raise ValueError("migration_issues는 문자열 배열이어야 합니다.")
    return result


def annotation_schema(options: dict, *, draft: bool = False) -> dict:
    def feature_schema(keys):
        return {"type": "object", "additionalProperties": False, "required": keys,
                "properties": {key: {"type": "string", "minLength": 1, "maxLength": 4000} for key in keys}}
    groups = options["categories"]
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"저장소 registration item {'초안' if draft else '엄격'} 계약 v{SCHEMA_VERSION}",
        "type": "object", "additionalProperties": False,
        "required": ["category", "sub_category", "item_name", "color", "features"],
        "properties": {
            "category": {"enum": [group["major_name"] for group in groups] + ([None] if draft else [])},
            "sub_category": {"type": "string"},
            "item_name": {"type": "string", "minLength": 1, "maxLength": 200},
            "color": {"enum": options["colors"] + ([None] if draft else [])},
            "features": {"type": "object"},
        }, "allOf": [], "x-repository-source": options["source"],
    }
    for group in groups:
        category = group["major_name"]
        schema["allOf"].append({"if": {"properties": {"category": {"const": category}}},
            "then": {"properties": {
                "sub_category": {"enum": [""] + [minor["minor_name"] for minor in group["minors"]]},
                "features": feature_schema(options["templates"][category]),
            }}})
    if draft:
        schema["allOf"].append({"if": {"properties": {"category": {"type": "null"}}},
            "then": {"properties": {"sub_category": {"const": ""},
                                      "features": feature_schema(options["default_template"])}}})
    return schema


def write_schema_artifacts(schema_dir: Path = SCHEMA_DIR, source_path: Path = DEFAULT_SOURCE_PATH) -> dict:
    """옵션·스키마를 같은 저장소 상수에서 생성한다. 기존 v2는 먼저 백업한다."""
    schema_dir = Path(schema_dir)
    options = load_repository_contract(source_path)
    old = schema_dir / "visual_annotation.schema.json"
    backup_dir = schema_dir.parent / "data" / "backups" / "schema-v2"
    if old.is_file() and "major_category" in json.loads(old.read_text(encoding="utf-8")).get("properties", {}):
        backup_dir.mkdir(parents=True, exist_ok=True)
        for path in schema_dir.iterdir():
            if path.is_file() and not (backup_dir / path.name).exists():
                shutil.copy2(path, backup_dir / path.name)
    schema_dir.mkdir(parents=True, exist_ok=True)
    def write(name, value):
        (schema_dir / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write("label_options.json", options)
    write("visual_annotation.schema.json", annotation_schema(options))
    write("draft_annotation.schema.json", annotation_schema(options, draft=True))
    write("taxonomy.json", {"version": SCHEMA_VERSION, "source": options["source"], "categories": options["categories"]})
    with (schema_dir / "categories.csv").open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["major_name", "minor_name"])
        writer.writerows((group["major_name"], minor["minor_name"]) for group in options["categories"] for minor in group["minors"])
    write("example_annotation.json", {
        "category": "가방", "sub_category": "백팩", "item_name": "백팩", "color": "블랙(검정)색",
        "features": {**{name: UNKNOWN for name in options["templates"]["가방"]}, "특이사항": "앞면 아래 작은 흠집"},
    })
    return {"schema_version": SCHEMA_VERSION, "categories": len(options["categories"]),
            "subcategories": sum(len(group["minors"]) for group in options["categories"]),
            "colors": len(options["colors"]), "source": options["source"],
            "legacy_backup": str(backup_dir) if backup_dir.exists() else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema-dir", type=Path, default=SCHEMA_DIR)
    args = parser.parse_args(argv)
    print(json.dumps(write_schema_artifacts(args.schema_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
