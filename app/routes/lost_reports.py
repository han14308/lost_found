"""분실물 폼 접수: 필수 항목 4개와 마지막 특이사항 입력."""
from datetime import date
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from pydantic import ValidationError
from psycopg.types.json import Jsonb

from agents.lost_intake import new_state
from agents.lost_schema import Color, LostReport
from app import intake_store as store

router = APIRouter(prefix="/api", tags=["분실물 접수"])


async def text_only_form(request: Request):
    if "photo" in await request.form():
        raise HTTPException(422, "사진 접수는 지원하지 않습니다. 특이사항을 글로 입력해주세요.")


@router.post("/lost-reports", status_code=201, dependencies=[Depends(text_only_form)])
def create_lost_report(item_name: str = Form(...), lost_date: date = Form(...),
                       place: str = Form(...), color: Color = Form(...),
                       special_notes: str = Form("", max_length=400)):
    try:
        fields = LostReport(item_name=item_name, lost_date=lost_date, place=place, color=color,
                            special_notes=special_notes.strip() or "없음").model_dump(
            mode="json", exclude_none=True)
    except ValidationError:
        raise HTTPException(422, "물품명·오늘 이전 또는 오늘 날짜·장소·표준 색상·특이사항(400자 이내)을 확인해주세요.") from None
    state = {**new_state(), "fields": fields}
    user_id = uuid4().hex
    with store.connect() as conn:
        row = conn.execute("""INSERT INTO lost_reports (draft_id,bot_id,user_id,fields)
            VALUES (%s,'web',%s,%s) RETURNING id""", (state["draft_id"], user_id, Jsonb(fields))).fetchone()
    return {"report_id": f"L-{row['id']:06d}", "status": "submitted"}
