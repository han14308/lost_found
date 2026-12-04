"""Forward the standalone search UI to the canonical search service."""
import os
from datetime import date

import httpx
from fastapi import APIRouter, Form
from starlette.responses import JSONResponse

from app.embeddings import normalize

router = APIRouter(prefix="/api")


def request_root(method, path, **kwargs):
    url = (os.getenv("ROOT_SEARCH_API_URL") or "http://127.0.0.1:8000").rstrip("/")
    try:
        response = httpx.request(method, url + path, timeout=httpx.Timeout(180, connect=5),
                                 trust_env=False, follow_redirects=False, **kwargs)
        if response.status_code in {200, 422}:
            return JSONResponse(response.json(), status_code=response.status_code)
    except (httpx.HTTPError, ValueError):
        pass
    return JSONResponse({"detail": "검색 서버에 연결할 수 없습니다. 잠시 후 다시 시도해주세요."}, status_code=503)


@router.get("/search/colors")
def search_colors():
    return request_root("GET", "/api/categories")


@router.post("/search")
def find_lost_item(item_name: str = Form(""), lost_date: str = Form(""), place: str = Form(""),
                   color: str = Form(""), special_notes: str = Form("")):
    try:
        date.fromisoformat(lost_date)
    except ValueError:
        return JSONResponse({"detail": "분실 날짜의 입력 형식을 확인해주세요."}, status_code=422)
    if not all(map(normalize, (item_name, place, color))) or len(special_notes) > 400:
        return JSONResponse({"detail": "필수 검색 항목과 입력 형식을 확인해주세요."}, status_code=422)
    return request_root("POST", "/api/search", data={
        "item_name": item_name, "lost_date": lost_date, "place": place,
        "color": color, "special_notes": special_notes,
    })
