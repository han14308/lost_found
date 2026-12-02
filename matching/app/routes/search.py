"""분실자가 입력한 검색 조건을 검증한다."""
import logging
from datetime import date
from typing import Literal

from fastapi import APIRouter, Form, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from langchain_core.exceptions import OutputParserException
from openai import OpenAIError
from pydantic import ValidationError
from starlette.responses import JSONResponse

from agents.categories import COLORS
from app import embeddings, search

logger = logging.getLogger(__name__)
FIELD_LABELS = {
    "item_name": "물품명", "lost_date": "분실 날짜", "place": "분실 위치",
    "color": "색상", "special_notes": "특이사항",
}


class SearchRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                errors = exc.errors()
                missing = any(error["type"] == "missing" for error in errors)
                fields = {error["loc"][-1] for error in errors if error["loc"]}
                labels = ", ".join(label for field, label in FIELD_LABELS.items() if field in fields)
                message = "필수 검색 항목을 입력해 주세요." if missing else "검색 입력 형식이 올바르지 않습니다."
                if labels:
                    message = f"{message} 확인 항목: {labels}"
                return JSONResponse(status_code=422, content={"detail": message})
            except HTTPException as exc:
                if exc.status_code == 400:
                    return JSONResponse(status_code=400, content={"detail": "검색 입력을 읽을 수 없습니다. 다시 입력해 주세요."})
                raise
            except Exception as exc:
                logger.error("검색 처리 중 서버 오류 (%s)", type(exc).__name__)
                return JSONResponse(status_code=500, content={"detail": "서버 오류로 검색을 완료하지 못했습니다. 다시 시도해 주세요."})

        return handle


router = APIRouter(prefix="/api", route_class=SearchRoute)


@router.post("/search")
def find_lost_item(item_name: str = Form(...), lost_date: date = Form(...), place: str = Form(...),
                   color: Literal[tuple(COLORS)] = Form(...), special_notes: str = Form(...)):
    item_name = embeddings.normalize(item_name)
    for field, value in (("item_name", item_name), ("place", place), ("special_notes", special_notes)):
        if not embeddings.normalize(value):
            raise HTTPException(422, f"필수 검색 항목을 입력해 주세요. 확인 항목: {FIELD_LABELS[field]}")
    try:
        return search.search(item_name, color=color, special_notes=special_notes)
    except search.ClassificationUnavailable:
        raise HTTPException(422, "물품을 분류하지 못했습니다. 물품의 종류가 드러나도록 물품명을 입력해 주세요.") from None
    except (OpenAIError, OutputParserException, ValidationError) as exc:
        logger.warning("검색 물품 분류 모델 오류 (%s)", type(exc).__name__)
        raise HTTPException(503, "물품 분류 서비스에 오류가 발생했습니다. 다시 시도해 주세요.") from None
