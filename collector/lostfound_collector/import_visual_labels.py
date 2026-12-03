"""Codex가 사진을 새로 판독한 8필드 결과를 백업 후 한 트랜잭션으로 적용한다."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from lostfound_collector.annotations import validate_annotation, validate_review_metadata
from lostfound_collector.common_contract import SCHEMA_VERSION, load_common_contract
from lostfound_collector.storage import DEFAULT_DB_PATH


def import_labels(paths, db_path=DEFAULT_DB_PATH, *, apply=False):
    db_path = Path(db_path).resolve()
    options = load_common_contract()
    labels = {}
    for path in paths:
        entries = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(entries, list):
            raise ValueError("판독 파일은 배열이어야 합니다.")
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"id", "annotation", "review_notes"}:
                raise ValueError("판독 항목은 id, annotation, review_notes를 포함해야 합니다.")
            item_id = entry["id"]
            if type(item_id) is not int or item_id < 1 or item_id in labels:
                raise ValueError("물품 ID가 잘못되었거나 중복되었습니다.")
            annotation = validate_annotation(entry["annotation"], options)
            notes = validate_review_metadata({"visual_review_notes": entry["review_notes"]})["visual_review_notes"]
            labels[item_id] = {"annotation": annotation, "notes": notes}
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        items = {row["id"]: dict(row) for row in connection.execute("SELECT * FROM found_items")}
        before = {row["item_id"]: dict(row) for row in connection.execute("SELECT * FROM item_annotations")}
        if set(labels) != set(items):
            raise ValueError(f"전체 사진과 판독 ID가 일치하지 않습니다. 누락 {len(set(items)-set(labels))}, 추가 {len(set(labels)-set(items))}")
        prepared = []
        compatible = 0
        now = datetime.now(timezone.utc).isoformat()
        for item_id, entry in sorted(labels.items()):
            old = before.get(item_id)
            annotation = entry["annotation"]
            try:
                validate_annotation(annotation, options, require_complete=True)
                compatible += 1
            except ValueError:
                if not entry["notes"]:
                    raise ValueError(f"ID {item_id}: 미확정 값의 판독 사유가 없습니다.") from None
            if old and old["schema_version"] == SCHEMA_VERSION:
                previous_notes = json.loads(old["review_metadata_json"]).get("visual_review_notes", [])
                if json.loads(old["annotation_json"]) == annotation and previous_notes == entry["notes"]:
                    continue
                raise ValueError(f"ID {item_id}: 이미 새 형식인 결과를 덮어쓸 수 없습니다. 웹에서 수정하세요.")
            metadata = json.loads(old["review_metadata_json"]) if old else {}
            metadata.update({"has_personal_info": annotation["has_personal_info"],
                             "visual_review_notes": entry["notes"],
                             "visual_review_method": "codex-direct-visual-from-scratch",
                             "visual_review_at": now})
            metadata = validate_review_metadata(metadata)
            prepared.append({"item_id": item_id, "annotation_json": json.dumps(annotation, ensure_ascii=False),
                             "review_metadata_json": json.dumps(metadata, ensure_ascii=False),
                             "status": "draft", "revision": old["revision"] + 1 if old else 1,
                             "updated_at": now, "model": "codex-direct-visual-v4", "schema_version": SCHEMA_VERSION})
        report = {"schema_version": SCHEMA_VERSION, "photos": len(items), "ready": compatible,
                  "unresolved": len(items)-compatible, "candidates": len(prepared), "applied": 0}
        if not apply or not prepared:
            return report
        # Validate every source before modifying any annotation.
        image_root = (db_path.parent / "images").resolve()
        for row in items.values():
            path = (db_path.parent / row["image_path"]).resolve()
            if not path.is_relative_to(image_root) or hashlib.sha256(path.read_bytes()).hexdigest() != row["image_sha256"]:
                raise ValueError("원본 사진의 경로 또는 해시가 변경되었습니다.")
        backup_dir = db_path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = backup_dir / f"before-common-v4-{stamp}-{uuid4().hex[:6]}.sqlite3"
        with closing(sqlite3.connect(backup_path)) as backup:
            connection.backup(backup)
        report["backup"] = str(backup_path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            current = {row["item_id"]: dict(row) for row in connection.execute("SELECT * FROM item_annotations")}
            current_items = {row["id"]: dict(row) for row in connection.execute("SELECT * FROM found_items")}
            if current != before or current_items != items:
                raise ValueError("판독 적용 준비 중 DB가 변경되었습니다. 다시 확인하세요.")
            for row in prepared:
                old = before.get(row["item_id"])
                if old:
                    history = connection.execute("SELECT annotation_json FROM annotation_history WHERE item_id=? AND revision=?",
                                                 (old["item_id"], old["revision"])).fetchone()
                    if not history or history["annotation_json"] != old["annotation_json"]:
                        raise ValueError("기존 판독 이력이 누락되었거나 일치하지 않습니다.")
                connection.execute("""INSERT INTO item_annotations
                    (item_id,annotation_json,review_metadata_json,status,revision,updated_at,model,schema_version)
                    VALUES(:item_id,:annotation_json,:review_metadata_json,:status,:revision,:updated_at,:model,:schema_version)
                    ON CONFLICT(item_id) DO UPDATE SET annotation_json=excluded.annotation_json,
                    review_metadata_json=excluded.review_metadata_json,status=excluded.status,revision=excluded.revision,
                    updated_at=excluded.updated_at,model=excluded.model,schema_version=excluded.schema_version""", row)
                connection.execute("""INSERT INTO annotation_history
                    (item_id,annotation_json,review_metadata_json,status,revision,updated_at,model,schema_version)
                    VALUES(:item_id,:annotation_json,:review_metadata_json,:status,:revision,:updated_at,:model,:schema_version)""", row)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        report["applied"] = len(prepared)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    report = import_labels(args.paths, args.db, apply=args.apply)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
