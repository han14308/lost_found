"""분실물 폼 접수: 필수 항목 4개와 선택 사진 1장."""
from datetime import date
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import ValidationError
from psycopg.types.json import Jsonb

from agents.lost_intake import Turn, new_state
from agents.lost_schema import Color, LostReport
from app import intake_store as store
from app.intake_photos import MAX_PHOTO, PhotoError, analyze_photo, decode_photo, photo_field_additions, save_photo

router = APIRouter(prefix="/api", tags=["분실물 접수"])


@router.post("/lost-reports", status_code=201)
def create_lost_report(item_name: str = Form(...), lost_date: date = Form(...),
                       place: str = Form(...), color: Color = Form(...),
                       photo: UploadFile | None = File(None)):
    try:
        fields = LostReport(item_name=item_name, lost_date=lost_date, place=place, color=color).model_dump(
            mode="json", exclude_none=True)
    except ValidationError:
        raise HTTPException(422, "물품명(100자 이내)·장소(200자 이내)·표준 색상을 확인해주세요.") from None
    image = None
    if photo is not None:
        try:
            image = decode_photo(photo.file.read(MAX_PHOTO + 1))
        except PhotoError as error:
            raise HTTPException(422, str(error)) from None
        finally:
            photo.file.close()
        fields["photo"] = image.id
        fields.update(photo_field_additions(fields, analyze_photo(image, item_name)))
    state = {**new_state(), "fields": fields}
    user_id = uuid4().hex
    with store.connect() as conn:
        save_photo(conn, Turn(state, {}, photo=image), "web", user_id)
        row = conn.execute("""INSERT INTO lost_reports (draft_id,bot_id,user_id,fields)
            VALUES (%s,'web',%s,%s) RETURNING id""", (state["draft_id"], user_id, Jsonb(fields))).fetchone()
    return {"report_id": f"L-{row['id']:06d}", "status": "submitted", "has_photo": image is not None}
