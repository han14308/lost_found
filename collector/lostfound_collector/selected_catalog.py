"""선별한 사진 50개의 재질·형태 분리 검수 화면. 기본 포트 8002."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from lostfound_collector.annotations import AnnotationStore, load_label_options, validate_annotation
from lostfound_collector.api import create_router
from lostfound_collector.catalog import STATIC_DIR
from lostfound_collector.storage import DEFAULT_DB_PATH, initialize_db

PACKAGE = Path(DEFAULT_DB_PATH).parent / "selected50" / "dataset50"
SELECTED_DB = PACKAGE / "catalog.sqlite3"
SELECTED_OPTIONS = PACKAGE / "label_options.json"


def prepare_catalog(package_dir=PACKAGE, source_db=DEFAULT_DB_PATH):
    package_dir = Path(package_dir).resolve()
    records = json.loads((package_dir / "dataset.json").read_text(encoding="utf-8"))
    options_path = package_dir / "label_options.json"
    options = load_label_options(options_path)
    if len(records) != 50 or len({row["id"] for row in records}) != 50:
        raise ValueError("서로 다른 50개 자료가 필요합니다.")
    for row in records:
        validate_annotation(row["annotation"], options, require_complete=True)
        image_path = (package_dir / row["image_path"]).resolve()
        if not image_path.is_relative_to(package_dir / "images") or hashlib.sha256(image_path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("선별 사진의 경로 또는 해시가 일치하지 않습니다.")
    db_path = package_dir / "catalog.sqlite3"
    if db_path.exists():
        with closing(sqlite3.connect(db_path)) as db:
            ids = {row[0] for row in db.execute("SELECT id FROM found_items")}
            versions = {row[0] for row in db.execute("SELECT schema_version FROM item_annotations")}
        if ids != {row["id"] for row in records} or versions != {"5.0"}:
            raise ValueError("기존 검수 DB가 선별본과 다릅니다. 덮어쓰지 않습니다.")
        return {"records": len(ids), "database": str(db_path), "preserved_existing_reviews": True}
    temporary = package_dir / f"catalog-preparing-{uuid4().hex}.sqlite3"
    try:
        initialize_db(temporary)
        with closing(sqlite3.connect(Path(source_db).resolve().as_uri() + "?mode=ro", uri=True)) as source:
            source.row_factory = sqlite3.Row
            source.execute("BEGIN")
            original = {row["id"]: dict(row) for row in source.execute("SELECT * FROM found_items")}
        with closing(sqlite3.connect(temporary)) as target, target:
            columns = [row[1] for row in target.execute("PRAGMA table_info(found_items)")]
            query = "INSERT INTO found_items (" + ",".join(columns) + ") VALUES (" + ",".join("?" for _ in columns) + ")"
            target.executemany(query, [tuple(original[row["id"]][key] for key in columns) for row in records])
            target.execute("CREATE TABLE selection_order (item_id INTEGER PRIMARY KEY, position INTEGER NOT NULL UNIQUE)")
            target.executemany("INSERT INTO selection_order VALUES (?,?)", [(row["id"], i) for i, row in enumerate(records)])
        annotations = AnnotationStore(temporary, options_path).initialize()
        for row in records:
            annotations.save(row["id"], row["annotation"], status=row["source_review_status"],
                             model="codex-direct-material-shape-v5", review_metadata={
                                 "visual_review_notes": row.get("split_review_notes", []),
                                 "visual_review_method": "selected50-material-shape-split"})
        temporary.replace(db_path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return {"records": 50, "database": str(db_path), "preserved_existing_reviews": False}


def create_app(db_path=SELECTED_DB, options_path=SELECTED_OPTIONS, static_dir=STATIC_DIR):
    app = FastAPI(title="선별 50개 · 사진 데이터셋 검수")
    app.include_router(create_router(db_path, options_path))
    app.mount("/assets", StaticFiles(directory=static_dir), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(Path(static_dir) / "selected50.html")

    @app.get("/download/annotations.json", include_in_schema=False)
    def download_annotations():
        if not Path(db_path).is_file():
            raise HTTPException(503, "선별 검수 자료를 준비해 주세요.")
        with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            connection.execute("BEGIN")
            has_order = connection.execute("SELECT 1 FROM sqlite_master WHERE name='selection_order'").fetchone()
            query = ("SELECT a.annotation_json FROM item_annotations a JOIN selection_order o ON o.item_id=a.item_id ORDER BY o.position"
                     if has_order else "SELECT annotation_json FROM item_annotations ORDER BY item_id")
            options = load_label_options(options_path)
            rows = [validate_annotation(json.loads(row[0]), options) for row in connection.execute(query)]
        return Response(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="annotations50.json"', "Cache-Control": "no-store"})
    return app


app = create_app()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        print(json.dumps(prepare_catalog(), ensure_ascii=False))
