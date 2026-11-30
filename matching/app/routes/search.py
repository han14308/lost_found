"""분실물 검색 요청은 사진 및 분실자 입력을 저장하지 않는다."""
import io
from datetime import date
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from openai import OpenAIError
from PIL import Image

from agents.categories import COLORS
from app import embeddings, search
from app.routes.drafts import MAX_PHOTO, PHOTO_TYPES

router = APIRouter(prefix="/api")


@router.post("/search")
def find_lost_item(item_name: str = Form(...), lost_date: date = Form(...), place: str = Form(...),
                   color: Literal[tuple(COLORS)] = Form(...),
                   photo: UploadFile | None = File(None)):
    item_name, place = embeddings.normalize(item_name), embeddings.normalize(place)
    if not item_name or not place:
        raise HTTPException(422, "물품명과 분실 위치를 입력해 주세요.")
    image = None
    if photo and photo.filename:
        data = photo.file.read(MAX_PHOTO + 1)
        if len(data) > MAX_PHOTO:
            raise HTTPException(413, "사진은 10MB까지 올릴 수 있습니다.")
        if data:
            try:
                with Image.open(io.BytesIO(data)) as source:
                    if f".{source.format.lower()}" not in PHOTO_TYPES:
                        raise ValueError("unsupported image")
                    source.thumbnail((2048, 2048))
                    # 픽셀만 복사해 사진 메타데이터를 제거한다.
                    converted = Image.new("RGB", source.size)
                    converted.paste(source.convert("RGB"))
                    buffer = io.BytesIO()
                    converted.save(buffer, "JPEG", quality=90)
                    image = buffer.getvalue()
            except (OSError, ValueError, Image.DecompressionBombError):
                raise HTTPException(422, "지원되는 사진 파일을 첨부해 주세요.") from None
        elif photo.filename != "blob" or photo.content_type != "application/octet-stream":
            raise HTTPException(422, "첨부한 사진 파일이 비어 있습니다. 다른 사진을 선택해 주세요.")
    try:
        return search.search(item_name, lost_date, place, image, color=color)
    except embeddings.EmbeddingError as exc:
        raise HTTPException(503, str(exc)) from exc
    except OpenAIError as exc:
        raise HTTPException(503, "gpt-6-luna에서 검색 조건을 분석할 수 없습니다.") from exc
