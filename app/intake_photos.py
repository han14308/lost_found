"""접수 사진 검증과 저장. 원본 URL·파일명·EXIF는 저장하거나 공개하지 않는다."""
from dataclasses import dataclass
from io import BytesIO
import warnings
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PHOTO = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000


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


def attach_photo(state, photo, caption="", *, handler=None):
    from agents.lost_intake import handle_message, new_state
    handler = handler or handle_message
    state = state or new_state()
    if state.get("stage") == "submitted":
        return handler(state, "분실물 접수", {})
    if state.get("stage") == "cancelled":
        state = new_state()
    state = {**state, "fields": {**state.get("fields", {}), "photo": photo.id},
             "confirm_token": None, "stage": "collecting"}
    # 사진과 함께 온 문구는 설명으로 취급한다. 이전 확정 버튼은 반드시 무효화한다.
    turn = handler(state, caption or "분실물 접수", {})
    if turn.state["fields"].get("photo") == photo.id:
        turn.photo = photo
        turn.answer = {**turn.answer, "text": "사진 1장을 첨부했습니다.\n" + turn.answer["text"]}
    return turn


def save_photo(conn, turn, bot_id, user_id):
    if turn.photo is None:
        return
    conn.execute("""INSERT INTO intake_photos (draft_id,id,bot_id,user_id,mime,data)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (draft_id) DO UPDATE
        SET id=EXCLUDED.id,mime=EXCLUDED.mime,data=EXCLUDED.data""",
        (turn.state["draft_id"], turn.photo.id, bot_id, user_id, turn.photo.mime, turn.photo.data))
