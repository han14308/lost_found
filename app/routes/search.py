"""웹 검색도 봇과 같은 특이사항 matching API를 사용한다."""
from datetime import date

import httpx
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import ValidationError

from agents.lost_schema import Color, LostReport
from app.intake_search import search

router = APIRouter(prefix="/api", tags=["습득물 매칭"])


@router.post("/search")
def find_lost_item(item_name: str = Form(...), lost_date: date = Form(...), place: str = Form(...),
                   color: Color = Form(...), special_notes: str = Form(..., min_length=1, max_length=400),
                   photo: UploadFile | None = File(None)):
    if photo is not None:
        photo.file.close()
        raise HTTPException(422, "사진 검색은 준비 중입니다. 사진 없이 텍스트 조건으로 검색해주세요.")
    try:
        fields = LostReport(item_name=item_name, lost_date=lost_date, place=place, color=color,
                            special_notes=special_notes)
    except ValidationError:
        raise HTTPException(422, "물품명·분실 날짜·장소·표준 색상·특이사항(400자 이내)을 확인해주세요.") from None
    try:
        result = search(fields.item_name, fields.lost_date, fields.place, color=fields.color,
                        special_notes=fields.special_notes)
        if not isinstance(result, dict) or not isinstance(result.get("notices"), list):
            raise ValueError("invalid matching response")
        return result
    except httpx.TimeoutException:
        raise HTTPException(504, "검색 시간이 초과됐습니다. 잠시 후 다시 시도해주세요.") from None
    except httpx.HTTPStatusError as error:
        if error.response.status_code in (400, 422):
            raise HTTPException(422, "물품의 종류가 드러나도록 물품명과 검색 조건을 확인해주세요.") from None
        raise HTTPException(503, "매칭 서비스에 오류가 발생했습니다. 잠시 후 다시 시도해주세요.") from None
    except httpx.RequestError:
        raise HTTPException(503, "매칭 서버에 연결하지 못했습니다. 잠시 후 다시 시도해주세요.") from None
    except ValueError:
        raise HTTPException(502, "매칭 결과를 읽지 못했습니다. 잠시 후 다시 시도해주세요.") from None
