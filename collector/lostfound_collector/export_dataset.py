"""중복 제거된 사진과 원본 출처를 라벨링용 JSONL로 내보낸다."""
import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from lostfound_collector.annotations import AnnotationValidationError, load_label_options, validate_annotation
from lostfound_collector.storage import DEFAULT_DB_PATH


METADATA_FIELDS = (
    "item_name", "category", "sub_category", "color", "description", "found_date",
    "found_place", "storage_place", "organization", "contact", "raw_json",
)


def source_record(record, provenance=None):
    raw = record.get("raw_json", {})
    if isinstance(raw, str):
        raw = json.loads(raw)
    record = {**record, "raw_json": raw}
    provenance = provenance or {}
    source = provenance.get("source", record["source"])
    return {
        "type": "police_api" if source == "police" else "uploaded_zip",
        "source_record_id": provenance.get("source_record_key") or json.dumps(
            [record["atc_id"], record["fd_sn"]], ensure_ascii=False),
        "original_filename": provenance.get("original_name") or raw.get("original_name") or None,
        "archive_sha256": provenance.get("archive_sha256") or raw.get("archive_sha256") or None,
        "original_image_sha256": record.get("image_sha256"),
        "source_metadata": {key: record.get(key, "") for key in METADATA_FIELDS},
    }


def export_dataset(db_path=DEFAULT_DB_PATH, output_path=None):
    db_path = Path(db_path).resolve()
    if not db_path.is_file():
        raise FileNotFoundError("데이터셋 DB가 없습니다.")
    output_path = Path(output_path) if output_path else db_path.parent / "dataset.jsonl"
    with closing(sqlite3.connect(str(db_path))) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        rows = [dict(row) for row in connection.execute("SELECT * FROM found_items ORDER BY id")]
        annotations = {}
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='item_annotations'").fetchone():
            options = load_label_options()
            columns = {row[1] for row in connection.execute("PRAGMA table_info(item_annotations)")}
            if not {"schema_version", "review_metadata_json"}.issubset(columns):
                raise ValueError("이전 판독 스키마입니다. import_visual_labels로 새 판독 결과를 먼저 적용하세요.")
            for annotation in connection.execute("SELECT * FROM item_annotations"):
                if annotation["schema_version"] != "4.0":
                    raise ValueError("이전 판독 스키마가 남아 있습니다. import_visual_labels로 새 판독 결과를 먼저 적용하세요.")
                if annotation["status"] not in {"draft", "reviewed"}:
                    raise ValueError("지원하지 않는 검수 상태가 있습니다. 라벨 저장소를 확인하세요.")
                label = validate_annotation(json.loads(annotation["annotation_json"]), options,
                                            require_complete=annotation["status"] == "reviewed")
                try:
                    validate_annotation(label, options, require_complete=True)
                    compatible, issue = True, None
                except AnnotationValidationError as error:
                    compatible, issue = False, str(error)
                annotations[annotation["item_id"]] = {
                    "annotation_status": annotation["status"],
                    "visual_annotation": label,
                    "review_metadata": json.loads(annotation["review_metadata_json"]),
                    "schema_compatible": compatible,
                    "schema_issue": issue,
                }
        sources = {}
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dataset_sources'").fetchone():
            for source in connection.execute("SELECT * FROM dataset_sources ORDER BY id"):
                source = dict(source)
                original = json.loads(source["raw_record_json"])
                sources.setdefault(source["canonical_item_id"], []).append(source_record(original, source))
    records = []
    for row in rows:
        records.append({
            "dataset_version": "3.0.0",
            "annotation_schema_version": "4.0",
            "asset_id": "sha256:" + row["image_sha256"],
            "catalog_id": row["id"],
            "image_path": row["image_path"],
            "sha256": row["image_sha256"],
            "width": row["image_width"],
            "height": row["image_height"],
            "sources": sources.get(row["id"]) or [source_record(row)],
            **annotations.get(row["id"], {"annotation_status": "pending", "visual_annotation": None,
                                          "review_metadata": {}, "schema_compatible": False,
                                          "schema_issue": "미작성"}),
        })
    if len({record["asset_id"] for record in records}) != len(records):
        raise ValueError("동일한 사진 해시가 남아 있습니다. 먼저 병합·중복 제거를 실행하세요.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".tmp")
    temporary.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    temporary.replace(output_path)
    # A downstream consumer can use this file without accepting nullable enum
    # values. Unresolved drafts remain in the complete dataset and a companion
    # pending file; no guesses are made to satisfy the strict repository model.
    compatible_rows, pending_rows = [], []
    for record in records:
        entry = {"catalog_id": record["catalog_id"], "image_path": record["image_path"],
                 "item": record["visual_annotation"]}
        if record["schema_compatible"]:
            compatible_rows.append(entry)
        else:
            pending_rows.append({**entry, "reason": record["schema_issue"]})
    for filename, entries in (("training_items.jsonl", compatible_rows),
                              ("training_items_pending.jsonl", pending_rows)):
        target = output_path.with_name(filename)
        temporary = target.with_suffix(".jsonl.tmp")
        temporary.write_text("".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries), encoding="utf-8")
        temporary.replace(target)
    summary = {
        "dataset_version": "3.0.0",
        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
        "records": len(records),
        "source_records": sum(len(row["sources"]) for row in records),
        "annotation_status": {
            status: sum(record["annotation_status"] == status for record in records)
            for status in ("pending", "draft", "reviewed")
        },
        "annotation_schema_version": "4.0",
        "schema_compatible_records": len(compatible_rows),
        "training_pending_records": len(pending_rows),
        "training_items_file": "training_items.jsonl",
        "training_pending_file": "training_items_pending.jsonl",
        "contract_source": load_label_options().get("source", {}),
        "record_schema": "../schema/dataset_record.schema.json",
        "annotation_schema": "../schema/draft_annotation.schema.json",
        "strict_annotation_schema": "../schema/visual_annotation.schema.json",
        "data_file": output_path.name,
        "image_paths_relative_to": "data/",
        "note": "API 분류·색상은 원본 참고 정보입니다. visual_annotation은 현재 저장된 사진 판독 라벨이며, draft는 검수 전 초안, reviewed는 웹에서 검수 완료한 자료입니다.",
    }
    output_path.with_name("dataset_manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    print(json.dumps(export_dataset(args.db, args.output), ensure_ascii=False))


if __name__ == "__main__":
    main()
