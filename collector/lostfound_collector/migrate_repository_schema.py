"""9필드 사진 라벨을 저장소 registration의 5필드 초안으로 변환한다.

기본은 읽기 전용 점검이다. --apply를 지정해야 DB를 백업하고 변경한다.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .repo_contract import (ANNOTATION_FIELDS, SCHEMA_VERSION, UNKNOWN, load_repository_contract,
                            validate_annotation, validate_review_metadata)
from .storage import DEFAULT_DB_PATH

LEGACY_FIELDS = frozenset({"item_name", "major_category", "minor_category", "color", "appearance_condition",
                           "distinctive_features", "image_quality", "brand", "has_personal_info"})
COLOR_MAP = {
    "검정": "블랙(검정)색", "흰색": "화이트(흰)색", "회색": "그레이(회)색",
    "빨강": "레드(빨강)색", "주황": "오렌지(선명한오렌지)색", "노랑": "엘로우(노랑)색",
    "초록": "그린(초록)색", "파랑": "블루(파랑)색", "남색": "다크블루(어두운파랑)색",
    "보라": "바이올렛(보라)색", "분홍": "핑크(연한핑크)색", "갈색": "브라운(갈)색",
    "베이지": "베이지(연한갈)색", "금색": "골드(금)색", "은색": "실버(은)색",
}
COLOR_WORDS = ("검정색", "검은색", "검정", "검은", "흰색", "흰", "하얀색", "하얀", "회색", "빨간색",
               "빨간", "빨강", "주황색", "주황", "노란색", "노란", "노랑", "초록색", "초록", "녹색",
               "파란색", "파란", "파랑", "남색", "보라색", "보라", "분홍색", "분홍", "갈색", "베이지색",
               "베이지", "금색", "은색", "투명한", "투명", "하늘색", "청록색", "연두색", "진청색",
               "연갈색", "블랙", "화이트", "그레이", "실버", "골드")
COLOR_TOKEN = "(?:" + "|".join(sorted(COLOR_WORDS, key=len, reverse=True)) + ")"
COLOR_PHRASE = "(?:(?:연한|짙은|밝은|어두운|진한)\\s+)?" + COLOR_TOKEN
LEADING_COLOR = re.compile("^" + COLOR_PHRASE + "(?:\\s*[·/,&]\\s*" + COLOR_PHRASE + ")*\\s+")


def migrate_annotation(legacy: dict, options: dict | None = None, *, status: str = "draft") -> tuple[dict, dict]:
    """기존 명시값만 옮긴다. 모델·재질·기종 등을 새로 추정하지 않는다."""
    options = options if options is not None else load_repository_contract()
    if not isinstance(legacy, dict) or set(legacy) != LEGACY_FIELDS:
        raise ValueError("변환 대상은 기존 9필드 라벨이어야 합니다.")
    groups = {group["major_name"]: [minor["minor_name"] for minor in group["minors"]] for group in options["categories"]}
    issues = []
    category = legacy["major_category"]
    if category not in groups:
        category = None
        issues.append("category_unconfirmed")
    original_sub = legacy["minor_category"]
    sub = original_sub if category is not None and original_sub in groups[category] else ""
    if original_sub and not sub:
        issues.append("legacy_sub_category_not_in_repository")
    original_color = legacy["color"]
    color = original_color if original_color in options["colors"] else COLOR_MAP.get(original_color)
    if color is None:
        issues.append("color_unconfirmed")
    original_name = legacy["item_name"]
    name = LEADING_COLOR.sub("", original_name.strip()).strip() if isinstance(original_name, str) else ""
    if name != original_name and original_name:
        issues.append("leading_color_removed_from_item_name")
    if not name:
        name = UNKNOWN
        issues.append("item_name_unconfirmed")
    keys = options["templates"].get(category, options["default_template"])
    features = {key: UNKNOWN for key in keys}
    brand = legacy["brand"]
    if isinstance(brand, str) and brand.strip():
        for key in ("제조사", "브랜드", "카드사"):
            if key in features:
                features[key] = brand.strip()
                break
    if category == "카드" and sub:
        features["카드 종류"] = sub
    if category == "증명서" and sub:
        features["종류"] = sub
    if "특이사항" in features:
        notes = []
        if isinstance(legacy["distinctive_features"], str) and legacy["distinctive_features"].strip():
            notes.append(legacy["distinctive_features"].strip())
        if legacy["appearance_condition"]:
            notes.append("외관 상태: " + ", ".join(legacy["appearance_condition"]))
        if notes:
            features["특이사항"] = "; ".join(notes)
    annotation = validate_annotation({"category": category, "sub_category": sub, "item_name": name,
                                      "color": color, "features": features}, options)
    metadata = validate_review_metadata({
        "appearance_condition": legacy["appearance_condition"], "image_quality": legacy["image_quality"],
        "has_personal_info": legacy["has_personal_info"], "original_color": original_color,
        "original_category": legacy["major_category"], "original_sub_category": original_sub,
        "original_item_name": original_name, "original_brand": brand,
        "original_distinctive_features": legacy["distinctive_features"],
        "migration_issues": issues, "migration_source_version": "2.0",
        "repository_contract_sha256": options["source"]["sha256"], "legacy_annotation_status": status,
    })
    return annotation, metadata


def _rows(connection):
    return [dict(row) for row in connection.execute("SELECT * FROM item_annotations ORDER BY item_id")]


def _prepare_plan(rows, options):
    plan, reports = [], []
    for row in rows:
        annotation = json.loads(row["annotation_json"])
        current_metadata = json.loads(row.get("review_metadata_json") or "{}")
        if set(annotation) == LEGACY_FIELDS:
            migrated, metadata = migrate_annotation(annotation, options, status=row["status"])
            metadata = validate_review_metadata({**current_metadata, **metadata})
            plan.append((row, migrated, metadata))
        elif set(annotation) == ANNOTATION_FIELDS:
            migrated = validate_annotation(annotation, options)
            metadata = validate_review_metadata(current_metadata)
            if row.get("schema_version") != SCHEMA_VERSION:
                plan.append((row, migrated, metadata))
        else:
            raise ValueError(f"항목 {row['item_id']}의 라벨 형식을 안전하게 변환할 수 없습니다.")
        try:
            validate_annotation(migrated, options, require_complete=True)
            compatible = True
        except ValueError:
            compatible = False
        reports.append({"item_id": row["item_id"], "repository_compatible": compatible,
                        "issues": metadata.get("migration_issues", [])})
    return plan, reports


def migrate_database(db_path: Path = DEFAULT_DB_PATH, *, apply: bool = False,
                     report_path: Path | None = None) -> dict:
    db_path = Path(db_path).resolve()
    options = load_repository_contract()
    mode = "rw" if apply else "ro"
    with closing(sqlite3.connect(db_path.as_uri() + f"?mode={mode}", uri=True, timeout=30)) as connection:
        connection.row_factory = sqlite3.Row
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='item_annotations'").fetchone():
            raise ValueError("사진 판독 라벨 테이블이 없습니다.")
        before = _rows(connection)
        plan, items = _prepare_plan(before, options)
        report = {"schema_version": SCHEMA_VERSION, "database": str(db_path), "apply": apply,
                  "total": len(before), "migration_candidates": len(plan), "migrated": 0,
                  "repository_compatible": sum(item["repository_compatible"] for item in items),
                  "requires_review": sum(not item["repository_compatible"] for item in items),
                  "source": options["source"], "backup": None, "items": items}
        if apply and plan:
            backup_dir = db_path.parent / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            backup_path = backup_dir / f"before-repository-migration-{stamp}-{uuid.uuid4().hex[:6]}.sqlite3"
            with closing(sqlite3.connect(backup_path)) as backup:
                connection.backup(backup)
            report["backup"] = str(backup_path)
            try:
                connection.execute("BEGIN IMMEDIATE")
                if _rows(connection) != before:
                    raise ValueError("변환 검증 중 라벨이 변경되었습니다. 다시 실행하세요.")
                connection.execute("""CREATE TABLE IF NOT EXISTS annotation_history (
                    id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, annotation_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('draft','reviewed')), revision INTEGER NOT NULL,
                    updated_at TEXT NOT NULL, model TEXT, schema_version TEXT NOT NULL DEFAULT '2.0',
                    review_metadata_json TEXT NOT NULL DEFAULT '{}', UNIQUE(item_id,revision))""")
                for table in ("item_annotations", "annotation_history"):
                    columns = {entry["name"] for entry in connection.execute(f"PRAGMA table_info({table})")}
                    if "schema_version" not in columns:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN schema_version TEXT NOT NULL DEFAULT '2.0'")
                    if "review_metadata_json" not in columns:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN review_metadata_json TEXT NOT NULL DEFAULT '{{}}'")
                for old, annotation, metadata in plan:
                    existing_history = connection.execute(
                        "SELECT annotation_json FROM annotation_history WHERE item_id=? AND revision=?",
                        (old["item_id"], old["revision"])).fetchone()
                    if existing_history and json.loads(existing_history["annotation_json"]) != json.loads(old["annotation_json"]):
                        raise ValueError("기존 라벨과 같은 수정 번호의 이력이 서로 다릅니다.")
                    connection.execute("""INSERT OR IGNORE INTO annotation_history
                        (item_id,annotation_json,status,revision,updated_at,model,schema_version,review_metadata_json)
                        VALUES(?,?,?,?,?,?,?,?)""", (old["item_id"], old["annotation_json"], old["status"], old["revision"],
                            old["updated_at"], old["model"], old.get("schema_version", "2.0"), old.get("review_metadata_json", "{}")))
                    record = {"item_id": old["item_id"], "annotation_json": json.dumps(annotation, ensure_ascii=False),
                              "review_metadata_json": json.dumps(metadata, ensure_ascii=False), "status": "draft",
                              "revision": old["revision"] + 1, "updated_at": datetime.now(timezone.utc).isoformat(),
                              "model": old["model"], "schema_version": SCHEMA_VERSION}
                    connection.execute("""UPDATE item_annotations SET annotation_json=:annotation_json,
                        review_metadata_json=:review_metadata_json,status=:status,revision=:revision,
                        updated_at=:updated_at,model=:model,schema_version=:schema_version WHERE item_id=:item_id""", record)
                    connection.execute("""INSERT INTO annotation_history
                        (item_id,annotation_json,review_metadata_json,status,revision,updated_at,model,schema_version)
                        VALUES(:item_id,:annotation_json,:review_metadata_json,:status,:revision,:updated_at,:model,:schema_version)""", record)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            report["migrated"] = len(plan)
        if report_path is not None:
            report_path = Path(report_path)
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    try:
        report = migrate_database(args.db, apply=args.apply, report_path=args.report)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"스키마 변환 중단: {error}")
        return 1
    print(json.dumps({key: value for key, value in report.items() if key != "items"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
