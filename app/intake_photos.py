"""접수 사진 검증과 저장. 원본 URL·파일명·EXIF는 저장하거나 공개하지 않는다."""
from dataclasses import dataclass
from io import BytesIO
import logging
import warnings
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

from agents.categories import CATEGORIES
from agents.lost_schema import ExtractedFields
from app import matching_photo

MAX_PHOTO = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000
logger = logging.getLogger(__name__)


class PhotoError(ValueError):
    pass


@dataclass
class Photo:
    id: str
    data: bytes
    mime: str = "image/jpeg"


def decode_photo(data):
    if len(data) > MAX_PHOTO:
        raise PhotoError("사진은 10MB 이하로 보내주세요.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as source:
                if source.format not in {"JPEG", "PNG", "WEBP", "GIF"}:
                    raise PhotoError("사진은 JPG, PNG, WEBP, GIF 형식으로 보내주세요.")
                if source.width * source.height > MAX_PIXELS:
                    raise PhotoError("사진 해상도는 2,000만 화소 이하로 보내주세요.")
                source.load()
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((2048, 2048))
                # 새 이미지로 복사하여 위치 정보 등 메타데이터를 모두 제거한다.
                clean = Image.new("RGB", image.size)
                clean.paste(image)
                output = BytesIO()
                clean.save(output, format="JPEG", quality=90)
    except PhotoError:
        raise
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError,
            Image.DecompressionBombWarning):
        raise PhotoError("사진 파일을 읽을 수 없습니다. 정상적인 이미지로 다시 보내주세요.") from None
    return Photo(uuid4().hex, output.getvalue())


def download_photo(client, url):
    try:
        with client.stream("GET", url, follow_redirects=False) as response:
            if response.status_code != 200:
                raise PhotoError("사진을 가져오지 못했습니다. 사진을 다시 보내주세요.")
            data = bytearray()
            for chunk in response.iter_bytes(64 * 1024):
                data.extend(chunk)
                if len(data) > MAX_PHOTO:
                    raise PhotoError("사진은 10MB 이하로 보내주세요.")
    except httpx.HTTPError:
        raise PhotoError("사진을 가져오지 못했습니다. 사진을 다시 보내주세요.") from None
    return decode_photo(bytes(data))


def kakao_photo_url(value):
    """카카오 이미지 CDN만 허용하고 리디렉션은 다운로드 단계에서 거부한다."""
    try:
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or not (url.hostname or "").endswith(".kakaocdn.net")
                or url.port not in (None, 443) or url.username or url.password or url.fragment):
            return None
        return urlunsplit(("https", url.netloc, url.path, url.query, ""))
    except ValueError:
        return None


def analyze_photo(photo, item_name=None):
    """matching 원본 분석 결과만 접수 필드로 변환한다. 실패해도 첨부는 보존한다."""
    try:
        result = matching_photo.photo_conditions(photo.data, item_name)
        if result is None:
            return {}
        category, sub_category, color, features = result
        if category not in CATEGORIES:
            return {}
        sub_category = sub_category if sub_category in CATEGORIES[category] else None
        fields = {"item_name": sub_category or category, "category": category,
                  "sub_category": sub_category, "color": color,
                  "public_features": "; ".join(f"{k}: {v}" for k, v in features.items())[:400] or None}
        return ExtractedFields.model_validate(fields).model_dump(mode="json", exclude_none=True)
    except Exception as exc:
        # 원본 사진·판독문·모델 응답은 로그에 남기지 않는다.
        logger.warning("접수 사진 분석 실패 (%s)", type(exc).__name__)
        return {}


def photo_field_additions(fields, analyzed):
    """직접 입력한 정보가 우선이며, 다른 물품으로 판독한 특징은 합치지 않는다."""
    if fields.get("category") and fields["category"] != analyzed.get("category"):
        return {}
    if (fields.get("sub_category") and analyzed.get("sub_category")
            and fields["sub_category"] != analyzed["sub_category"]):
        return {}
    return {key: value for key, value in analyzed.items() if not fields.get(key)}


def attach_photo(state, photo, caption="", *, handler=None):
    from agents.lost_intake import handle_message, new_state
    handler = handler or handle_message
    state = state or new_state()
    if state.get("stage") == "submitted":
        return handler(state, "분실물 접수", {})
    if state.get("stage") == "cancelled":
        state = new_state()
    fields = dict(state.get("fields", {}))
    # 사진 교체 시 이전 사진에서 자동 입력한 값만 제거한다. 사용자 수정은 보존한다.
    for key, value in state.get("photo_fields", {}).items():
        if fields.get(key) == value:
            fields.pop(key)
    state = {**state, "fields": {**fields, "photo": photo.id}, "photo_fields": {},
             "confirm_token": None, "stage": "collecting"}
    # 사진과 함께 온 문구는 설명으로 취급한다. 이전 확정 버튼은 반드시 무효화한다.
    turn = handler(state, caption or "분실물 접수", {})
    if turn.state["fields"].get("photo") == photo.id:
        analyzed = analyze_photo(photo, turn.state["fields"].get("item_name"))
        additions = photo_field_additions(turn.state["fields"], analyzed)
        if additions:
            state = {**turn.state, "fields": {**turn.state["fields"], **additions},
                     "photo_fields": additions, "stage": "collecting", "confirm_token": None}
            turn = handler(state, "분실물 접수", {})
        turn.photo = photo
        detail = ("사진에서 읽은 정보를 반영했습니다. 잘못 읽은 내용은 수정해주세요." if additions else
                  "직접 입력한 정보를 유지했습니다." if analyzed else
                  "사진의 물품 정보를 확인하지 못해 직접 입력으로 이어갑니다.")
        turn.answer = {**turn.answer, "text": f"사진 1장을 첨부했습니다. {detail}\n" + turn.answer["text"]}
    return turn


def save_photo(conn, turn, bot_id, user_id):
    if turn.photo is None:
        return
    conn.execute("""INSERT INTO intake_photos (draft_id,id,bot_id,user_id,mime,data)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (draft_id) DO UPDATE
        SET id=EXCLUDED.id,mime=EXCLUDED.mime,data=EXCLUDED.data""",
        (turn.state["draft_id"], turn.photo.id, bot_id, user_id, turn.photo.mime, turn.photo.data))
