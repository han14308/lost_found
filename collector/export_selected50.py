"""선별한 50장과 재질/형태 직접 판독을 별도 DB·JSON·사진 묶음으로 내보낸다."""
import hashlib
import json
import shutil
import sqlite3
import zipfile
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator
from lostfound_collector.common_contract import annotation_schema, load_common_contract

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
WORK = DATA / "selected50"
FIELDS = ["category", "sub_category", "item_name", "brand", "material", "shape", "color",
          "distinctive_features", "has_personal_info"]


def main():
    selection = json.loads((WORK / "selection_manifest.json").read_text(encoding="utf-8"))
    selected = selection["items"]
    if len(selected) != 50 or len({row["id"] for row in selected}) != 50:
        raise ValueError("선별 대상은 서로 다른 사진 50개여야 합니다.")
    split = {}
    for index in (1, 2, 3):
        rows = json.loads((WORK / f"part{index}-split.json").read_text(encoding="utf-8-sig"))
        for row in rows:
            if set(row) != {"id", "material", "shape", "notes"} or row["id"] in split:
                raise ValueError("분리 판독의 필드 또는 ID가 잘못되었습니다.")
            if not isinstance(row["notes"], list) or any(not isinstance(note, str) for note in row["notes"]):
                raise ValueError("판독 메모 형식이 잘못되었습니다.")
            split[row["id"]] = row
    if set(split) != {row["id"] for row in selected}:
        raise ValueError("선별 사진과 재질/형태 판독 ID가 일치하지 않습니다.")

    schema = annotation_schema()
    schema["title"] = "선별 사진 공통 9필드 v5.0 (재질/형태 분리)"
    schema["required"] = FIELDS
    shape_property = schema["properties"].pop("material_shape")
    schema["properties"]["material"] = shape_property.copy()
    schema["properties"]["shape"] = shape_property.copy()
    schema["x-contract-source"]["item_shape"] = "selected50-nine-fields-material-and-shape"
    validator = Draft202012Validator(schema)
    records = []
    with closing(sqlite3.connect((DATA / "lost_found.sqlite3").as_uri() + "?mode=ro", uri=True)) as source:
        source.row_factory = sqlite3.Row
        source.execute("BEGIN")
        live = {row["item_id"]: dict(row) for row in source.execute("SELECT * FROM item_annotations")}
        reviewed_ids = {item_id for item_id, row in live.items() if row["status"] == "reviewed"}
        if not reviewed_ids.issubset(split):
            raise ValueError("선별 후 검수 완료 항목이 추가됐습니다. 최신 검수 항목을 선별에 포함하세요.")
        for row in selected:
            current = live[row["id"]]
            if (current["revision"] != row["revision"] or current["status"] != row["status"]
                    or json.loads(current["annotation_json"]) != row["annotation"]):
                raise ValueError(f"ID {row['id']}가 선별 후 수정되었습니다. 최신 검수값을 반영하세요.")
            result = {key: row["annotation"][key] for key in FIELDS if key not in {"material", "shape"}}
            result.update({key: split[row["id"]][key] for key in ("material", "shape")})
            result = {key: result[key].strip() if key in {"material", "shape"} and isinstance(result[key], str)
                      else result[key] for key in FIELDS}
            validator.validate(result)
            image_path = (DATA / row["image_path"]).resolve()
            if not image_path.is_relative_to((DATA / "images").resolve()):
                raise ValueError("사진 경로가 images 폴더 밖을 가리킵니다.")
            if hashlib.sha256(image_path.read_bytes()).hexdigest() != row["image_sha256"]:
                raise ValueError("원본 사진 해시가 일치하지 않습니다.")
            records.append({"id": row["id"], "image_path": row["image_path"], "sha256": row["image_sha256"],
                            "source_review_status": row["status"], "source_revision": row["revision"],
                            "annotation": result, "split_review_notes": split[row["id"]]["notes"]})
    if len({r["sha256"] for r in records}) != 50:
        raise ValueError("사진 중복이 있습니다.")

    output = WORK / "dataset50"
    output.mkdir(exist_ok=False)
    (output / "images").mkdir()
    for row in records:
        shutil.copy2(DATA / row["image_path"], output / row["image_path"])
    def write_json(name, value):
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_json("annotations.json", [row["annotation"] for row in records])
    write_json("dataset.json", records)
    (output / "dataset.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
    write_json("annotation.schema.json", schema)
    options = load_common_contract()
    options.update({"schema_version": "5.0", "fields": FIELDS})
    options["source"]["item_shape"] = "selected50-nine-fields-material-and-shape"
    write_json("label_options.json", options)
    with closing(sqlite3.connect(output / "dataset50.sqlite3")) as db, db:
        db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY,image_path TEXT NOT NULL UNIQUE,sha256 TEXT NOT NULL UNIQUE,"
                   "source_review_status TEXT NOT NULL,source_revision INTEGER NOT NULL,"
                   + ",".join(f"{key} TEXT NOT NULL" for key in FIELDS) + ",split_review_notes TEXT NOT NULL)")
        db.executemany("INSERT INTO items VALUES (" + ",".join("?" for _ in range(6 + len(FIELDS))) + ")",
                       [(r["id"], r["image_path"], r["sha256"], r["source_review_status"], r["source_revision"],
                         *(r["annotation"][key] for key in FIELDS), json.dumps(r["split_review_notes"], ensure_ascii=False)) for r in records])
    manifest = {"schema_version": "5.0", "created_at_utc": datetime.now(timezone.utc).isoformat(), "photos": 50,
                "source_review_status": dict(Counter(r["source_review_status"] for r in records)),
                "category_counts": dict(Counter(r["annotation"]["category"] for r in records)),
                "fields": FIELDS, "selection_rule": selection["selection_rule"],
                "note": "검수 상태는 원본 8필드의 상태입니다. 재질과 형태는 Codex가 사진을 다시 확인해 분리했습니다. 기존 7개 필드는 사용자 검수값을 그대로 보존했습니다."}
    write_json("manifest.json", manifest)
    (output / "README.txt").write_text(
        "사진 데이터셋 50개\n\n검수 완료 7개를 모두 포함하고 초안 43개를 분류별로 고르게 선별했습니다.\n"
        "material_shape를 material(재질), shape(형태)로 나눈 9필드입니다.\n"
        "원본의 나머지 7개 필드와 검수 이력 정보는 유지했습니다.\n"
        "source_review_status는 분리 전 원본의 검수 상태이며, 새 재질/형태는 Codex 직접 판독입니다.\n"
        "정확한 재질을 사진으로 확인할 수 없는 경우 확인 불가로 기록했습니다.\n\n"
        "dataset.json / dataset.jsonl: 사진 경로·ID·검수 상태·9필드 라벨을 연결한 50개 레코드\n"
        "annotations.json: 9필드 라벨만 포함한 50개 배열(dataset.json과 같은 순서)\n"
        "dataset50.sqlite3: items 테이블, 50행\nimages/: 원본 사진 50장\n"
        "annotation.schema.json: 9필드 검증 스키마\nlabel_options.json: 분류·색상 허용값\n"
        "manifest.json: 선별 기준과 건수\n\n기존 413개 전체 DB와 웹사이트는 변경하지 않았습니다.\n", encoding="utf-8")
    archive = WORK / "dataset50.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(output.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(WORK).as_posix())
    print(json.dumps({**manifest, "zip": str(archive), "zip_bytes": archive.stat().st_size}, ensure_ascii=False))


if __name__ == "__main__":
    main()
