"""matching과 같은 폼 계약. 현재 연결 범위는 텍스트 검색이다."""
from datetime import date

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from openai import OpenAIError
from pydantic import ValidationError

from agents.lost_schema import Color, LostReport
from app.search import search

router = APIRouter(prefix="/api", tags=["습득물 매칭"])


@router.post("/search")
def find_lost_item(item_name: str = Form(...), lost_date: date = Form(...), place: str = Form(...),
                   color: Color = Form(...), photo: UploadFile | None = File(None)):
    if photo is not None:
        photo.file.close()
        raise HTTPException(422, "사진 검색은 준비 중입니다. 사진 없이 텍스트 조건으로 검색해주세요.")
    try:
        fields = LostReport(item_name=item_name, lost_date=lost_date, place=place, color=color)
    except ValidationError:
        raise HTTPException(422, "물품명·분실 날짜·장소·표준 색상을 확인해주세요.") from None
    try:
        return search(fields.item_name, fields.lost_date, fields.place, color=fields.color)
    except OpenAIError:
        raise HTTPException(503, "검색 조건을 분석하지 못했습니다. 잠시 후 다시 시도해주세요.") from None
