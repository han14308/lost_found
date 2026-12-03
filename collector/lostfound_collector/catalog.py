"""수집 DB 웹 화면: uvicorn lostfound_collector.catalog:app --port 8001."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from lostfound_collector.api import create_router
from lostfound_collector.storage import DEFAULT_DB_PATH

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


def create_app(db_path: Path = DEFAULT_DB_PATH) -> FastAPI:
    app = FastAPI(title="습득물 아카이브", description="습득물 사진·원본정보 조회와 이미지 판독 검수")
    app.include_router(create_router(db_path))
    app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
