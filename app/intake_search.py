"""확정된 접수의 텍스트 조건으로 검색한다. 사진/본인확인 특징은 전달하지 않는다."""
import logging
from pydantic import ValidationError

from agents.lost_intake import Turn, button, reply
from agents.lost_schema import LostReport, normalize_legacy_fields
from app.search import search

logger = logging.getLogger(__name__)


def search_turn(state):
    if not state or state.get("stage") != "submitted":
        return Turn(state, reply("접수를 먼저 확정한 뒤 검색해주세요."))
    try:
        fields = LostReport.model_validate(normalize_legacy_fields(state.get("fields", {})))
    except ValidationError:
        return Turn(state, reply("이전 접수에 검색에 필요한 날짜·장소·표준 색상 정보가 부족합니다. 새 접수로 정보를 입력해주세요.", button("새 접수")))
    try:
        result = search(fields.item_name, fields.lost_date, fields.place, color=fields.color)
        notices = result["notices"]
        text = "현재 조건과 일치하는 습득물 공고가 없습니다." if not notices else f"조건에 맞는 후보 {len(notices)}건입니다."
        for notice in notices[:5]:
            text += (f"\n\n{notice['notice_id']} · {notice['item_name'][:100]}\n"
                     f"{notice['date']} · {notice['place'][:120]}\n보관기관: {notice['org'][:100] or '확인 필요'}")
        text += "\n\n사진을 제외한 텍스트 검색 결과이며, 실제 본인 물품인지는 확인이 필요합니다."
    except Exception as error:
        logger.warning("접수 검색 실패: %s", type(error).__name__)
        text = "검색을 완료하지 못했습니다. 접수는 저장되어 있습니다. 잠시 후 다시 검색해주세요."
    return Turn(state, reply(text, button("습득물 검색"), button("새 접수")))
