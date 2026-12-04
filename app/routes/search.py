"""Validate form input and return public ranked notices."""
import logging
from datetime import date

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError
from starlette.responses import JSONResponse

from agents.lost_schema import Color, LostReport
from app.search import SearchBlocked, search

logger = logging.getLogger(__name__)


class SearchRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse({"detail": "필수 검색 항목과 입력 형식을 확인해주세요."}, status_code=422)
            except HTTPException:
                raise
            except Exception as exc:
                logger.error("search request failed (%s)", type(exc).__name__)
                return JSONResponse({"detail": "검색을 완료하지 못했습니다. 다시 시도해주세요."}, status_code=503)

        return handle


router = APIRouter(prefix="/api", tags=["습득물 매칭"], route_class=SearchRoute)


@router.post("/search")
def find_lost_item(item_name: str = Form(...), lost_date: date = Form(...), place: str = Form(...),
                   color: Color = Form(...), photo: UploadFile | None = File(None),
                   special_notes: str = Form("", max_length=400)):
    if photo is not None:
        photo.file.close()
        raise HTTPException(422, "사진 검색은 준비 중입니다. 사진 없이 텍스트 조건으로 검색해주세요.")
    try:
        fields = LostReport(item_name=item_name, lost_date=lost_date, place=place, color=color)
    except ValidationError:
        raise HTTPException(422, "물품명·분실 날짜·장소·표준 색상을 확인해주세요.") from None
    try:
        return search(fields.item_name, fields.lost_date, fields.place, color=fields.color, special_notes=special_notes)
    except SearchBlocked:
        raise HTTPException(422, "물품명과 위치에서 개인정보 및 본인확인용 정보를 제거해 주세요.") from None
