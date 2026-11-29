"""사용자 장소 원문을 보존하면서 MCP 결과만 location에 넣는다."""
import logging

from agents.lost_schema import Location, UNKNOWN_ANSWERS
from mcp_server.client import call_tool
from mcp_server.subway import SOURCE_URL

logger = logging.getLogger(__name__)


def expand_location(fields, previous):
    place = fields.get("lost_place")
    if place == previous.get("lost_place"):
        return fields
    fields = {key: value for key, value in fields.items() if key != "location"}
    if not isinstance(place, str) or not place.strip() or len(place) > 200 or place in UNKNOWN_ANSWERS:
        return fields
    try:
        result = call_tool("intake_agent", "lookup_station", {"place": place}, timeout=10)
        if not result["ok"]:
            raise ValueError("MCP 역 조회 실패")
        location = Location.model_validate(result["data"])
        if location.query != place:
            raise ValueError("MCP 장소 불일치")
    except Exception as exc:
        # 부가 조회 실패로 접수 입력을 버리거나 대화를 중단하지 않는다.
        logger.warning("역 정보 조회 실패: %s", type(exc).__name__)
        location = Location(query=place, status="unavailable", source=SOURCE_URL)
    return {**fields, "location": location.model_dump()}
