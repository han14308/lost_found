"""확정된 접수의 필수 입력과 선택 사진을 기존 matching 검색 API로 전달한다."""
import logging
import os
import httpx
from pydantic import ValidationError

from agents.lost_intake import Turn, button, reply
from agents.lost_schema import LostReport, normalize_legacy_fields
from app.intake_store import report_photo

logger = logging.getLogger(__name__)


def search(item_name, lost_date, place, *, color, photo=None):
    url = os.getenv("MATCHING_API_URL", "http://127.0.0.1:8002").rstrip("/")
    data = {"item_name": item_name, "lost_date": lost_date.isoformat(), "place": place, "color": color}
    files = {"photo": ("photo.jpg", photo.data, photo.mime)} if photo is not None else None
    response = httpx.post(url + "/api/search", data=data, files=files,
                          timeout=httpx.Timeout(180, connect=5), follow_redirects=False, trust_env=False)
    response.raise_for_status()
    return response.json()


def search_turn(state, *, bot_id, user_id):
    if not state or state.get("stage") != "submitted":
        return Turn(state, reply("접수를 먼저 확정한 뒤 검색해주세요."))
    try:
        fields = LostReport.model_validate(normalize_legacy_fields(state.get("fields", {})))
    except ValidationError:
        return Turn(state, reply("이전 접수에 검색에 필요한 날짜·장소·표준 색상 정보가 부족합니다. 새 접수로 정보를 입력해주세요.", button("새 접수")))
    try:
        photo = report_photo(bot_id, user_id, state["draft_id"], fields.photo) if fields.photo else None
        result = search(fields.item_name, fields.lost_date, fields.place, color=fields.color, photo=photo)
        notices = result["notices"]
        text = "현재 조건과 일치하는 습득물 공고가 없습니다." if not notices else f"조건에 맞는 후보 {len(notices)}건입니다."
        for notice in notices[:5]:
            text += (f"\n\n{notice['notice_id']} · {notice['item_name'][:100]}\n"
                     f"{notice['date']} · {notice['place'][:120]}\n보관기관: {notice['org'][:100] or '확인 필요'}")
        mode = result["mode"]
        if mode == "photo_fallback":
            text += "\n\n사진을 판독하지 못해 입력한 텍스트 조건으로 검색했습니다."
        elif mode in {"photo_filter", "photo_vector"}:
            text += "\n\n사진 분석과 입력 조건으로 검색한 결과입니다."
        elif mode == "text":
            text += "\n\n입력한 텍스트 조건으로 검색한 결과입니다."
        else:
            raise ValueError("알 수 없는 matching 응답")
        text += " 실제 본인 물품인지는 확인이 필요합니다."
    except Exception as error:
        logger.warning("접수 검색 실패: %s", type(error).__name__)
        text = "검색을 완료하지 못했습니다. 접수는 저장되어 있습니다. 잠시 후 다시 검색해주세요."
    return Turn(state, reply(text, button("습득물 검색"), button("새 접수")))
