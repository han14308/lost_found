"""확정된 접수의 텍스트와 특이사항을 matching 검색 API로 전달한다."""
import logging
import os
from uuid import uuid4
import httpx
from pydantic import ValidationError

from agents.lost_intake import Turn, button, reply
from agents.lost_schema import LostReport, UNKNOWN_ANSWERS, normalize_legacy_fields

from app.search_privacy import approved_notes

logger = logging.getLogger(__name__)


def search(item_name, lost_date, place, *, color, special_notes=""):
    url = os.getenv("MATCHING_API_URL", "http://127.0.0.1:8000").rstrip("/")
    data = {"item_name": item_name, "lost_date": lost_date.isoformat(), "place": place, "color": color}
    if special_notes:
        data["special_notes"] = special_notes
    response = httpx.post(url + "/api/search", data=data,
                          timeout=httpx.Timeout(180, connect=5), follow_redirects=False, trust_env=False)
    response.raise_for_status()
    return response.json()


SEARCH_COMMANDS = {"습득물 검색", "다음 결과", "이전 결과", "검색 취소"}
PAGE_SIZE = 5


def is_search_message(state, message):
    cache = (state or {}).get("search") or {}
    return message in SEARCH_COMMANDS or bool(cache.get("awaiting_place") and message not in {
        "새 접수", "접수 취소", "분실물 접수", "도움말", "결과 확인", "접수하기", "수정하기"
    })


def page_turn(state, page):
    cache = state["search"]
    notices = cache["notices"]
    pages = max(1, (len(notices) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    text = (f"조건에 맞는 후보 {len(notices)}건 · {page + 1}/{pages}페이지" if notices else
            "현재 조건과 일치하는 습득물 공고가 없습니다.")
    if cache.get("place"):
        text += f"\n검색 장소: {cache['place']}"
    for notice in notices[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
        text += (f"\n\n{notice['notice_id']} · {notice['item_name']}\n"
                 f"{notice['date']} · {notice['place']}\n보관기관: {notice['org'] or '확인 필요'}")
    descriptions = {
        "photo_fallback": "사진을 판독하지 못해 입력한 텍스트 조건으로 검색했습니다.",
        "photo_filter": "사진 분석과 입력 조건으로 검색한 결과입니다.",
        "photo_vector": "사진 분석과 입력 조건으로 검색한 결과입니다.",
        "text": "입력한 텍스트 조건으로 검색한 결과입니다.",
        "embedding": "분류·색상이 같은 후보를 특이사항 유사도 순으로 표시합니다. 날짜·장소는 필터에 사용하지 않습니다.",
    }
    text += "\n\n" + descriptions[cache["mode"]] + " 실제 본인 물품인지는 확인이 필요합니다."
    if cache.get("embedding_failed"):
        text += "\n특이사항 유사도를 일부 계산하지 못해 해당 후보는 순위가 정확하지 않을 수 있습니다."
    buttons = []
    if page:
        buttons.append(button("이전 결과", search_id=cache["id"], page=page - 1))
    if page + 1 < pages:
        buttons.append(button("다음 결과", search_id=cache["id"], page=page + 1))
    return Turn({**state, "search": {**cache, "page": page}},
                reply(text, *buttons, button("습득물 검색"), button("새 접수")))


def search_turn(state, *, bot_id, user_id, message="습득물 검색", extra=None):
    if not state or state.get("stage") != "submitted":
        return Turn(state, reply("접수를 먼저 확정한 뒤 검색해주세요."))
    cache = state.get("search") or {}
    if message == "검색 취소":
        return Turn({**state, "search": None}, reply("검색을 취소했습니다. 접수는 그대로 보관됩니다.",
                    button("습득물 검색"), button("새 접수")))
    if message in {"다음 결과", "이전 결과"}:
        extra = extra or {}
        if "notices" not in cache or (extra.get("search_id") and extra["search_id"] != cache["id"]):
            return Turn(state, reply("이전 검색의 버튼입니다. 최신 검색 결과의 버튼을 눌러주세요.", button("습득물 검색")))
        target = extra.get("page", cache["page"] + (1 if message == "다음 결과" else -1))
        if type(target) is not int or target < 0:
            return Turn(state, reply("페이지를 확인하지 못했습니다.", button("습득물 검색")))
        return page_turn(state, target)
    try:
        stored = normalize_legacy_fields(state.get("fields", {}))
        fields = LostReport.model_validate({key: stored[key] for key in
            ("item_name", "lost_date", "place", "color", "special_notes") if key in stored})
    except ValidationError:
        return Turn(state, reply("이전 접수에 검색에 필요한 날짜·장소·표준 색상 정보가 부족합니다. 새 접수로 정보를 입력해주세요.", button("새 접수")))
    place = cache.get("place") or fields.place
    if cache.get("awaiting_place") and message not in SEARCH_COMMANDS:
        place = message.strip()
    if not place or place in UNKNOWN_ANSWERS or len(place) > 200:
        return Turn({**state, "search": {"awaiting_place": True}}, reply(
            "접수는 저장되어 있습니다. 검색 요청에 필요한 장소를 200자 이내로 입력해주세요. 예: 강남역\n현재 특이사항 매칭은 날짜·장소로 후보를 제한하지 않습니다.",
            button("검색 취소"), button("새 접수")))
    # 확정 신고의 원본은 보존하고, 추가 장소는 검색 조건으로만 저장한다.
    working = {**state, "search": {"place": place}} if cache.get("awaiting_place") else state
    try:
        params = {"color": fields.color}
        if notes := approved_notes(fields.special_notes or ""):
            params["special_notes"] = notes
        result = search(fields.item_name, fields.lost_date, place, **params)
        notices = result["notices"]
        mode = result.get("mode", "embedding")
        if mode not in {"photo_fallback", "photo_filter", "photo_vector", "text", "embedding"}:
            raise ValueError("알 수 없는 matching 응답")
        # 공개 표시 항목만 보관한다. 페이지 이동 때 사진 분석/검색을 다시 호출하지 않는다.
        notices = [{key: str(notice[key] or "")[:limit] for key, limit in {
            "notice_id": 100, "item_name": 100, "date": 20, "place": 120, "org": 100
        }.items()} for notice in notices]
        return page_turn({**working, "search": {"id": uuid4().hex, "notices": notices,
                         "mode": mode, "embedding_failed": bool(result.get("embedding_failed")),
                         "page": 0, "place": place}}, 0)
    except Exception as error:
        logger.warning("접수 검색 실패: %s", type(error).__name__)
        text = "검색을 완료하지 못했습니다. 접수는 저장되어 있습니다. 잠시 후 다시 검색해주세요."
    return Turn(working, reply(text, button("습득물 검색"), button("새 접수")))
