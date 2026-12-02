"""외부 서비스 없이 역 매칭, MCP 연결, 접수 위치 갱신을 검증한다."""
import asyncio
import unittest
from unittest.mock import patch

from mcp import Client

from agents.lost_intake import extract_information, new_state, handle_message
from agents.lost_schema import ExtractedFields, LostReport
from mcp_server.client import is_allowed
from mcp_server.lost_mcp import mcp
from mcp_server.subway import SOURCE_URL, lookup_station, parse_stations


FIXTURE = '''var lines = {
 "2": {"attr": {"data-label": "2호선"}, "stations": [
   {"station-cd": "0222", "data-uid": "0222", "station-nm": "강남",},
   {"station-cd": "0216", "data-uid": "0216", "station-nm": "잠실"},
   {"station-cd": "0240", "data-uid": "0240", "station-nm": "신촌"}]},
 "S": {"attr": {"data-label": "신분당선"}, "stations": [
   {"station-cd": "4307", "data-uid": "0222", "station-nm": "강남"}]},
 "K": {"attr": {"data-label": "경의·중앙선"}, "stations": [
   {"station-cd": "1000", "data-uid": "1000", "station-nm": "서울역"},
   {"station-cd": "1001", "data-uid": "1001", "station-nm": "신촌"}]}
};'''


class SubwayTests(unittest.TestCase):
    def setUp(self):
        data = patch("mcp_server.subway.load_stations", return_value=parse_stations(FIXTURE))
        data.start()
        self.addCleanup(data.stop)

    def test_transfer_and_name_boundaries(self):
        result = lookup_station("강남역 2번 출구")
        self.assertEqual(result["stations"][0]["lines"], ["2호선", "신분당선"])
        self.assertEqual(len(result["stations"]), 1)
        self.assertEqual(lookup_station("서울역에서")["stations"][0]["station_name"], "서울역")
        self.assertEqual(lookup_station("강남")["status"], "matched")
        for place in ["신강남역", "강남역삼동", "집 앞", "없는역"]:
            self.assertEqual(lookup_station(place)["status"], "not_found")

    def test_multiple_stations_and_homonyms_remain_candidates(self):
        self.assertEqual(len(lookup_station("강남역에서 잠실역까지")["stations"]), 2)
        self.assertEqual(len(lookup_station("신촌역")["stations"]), 2)

    def test_source_format_failure(self):
        with self.assertRaises(ValueError):
            parse_stations("<html>일시 장애</html>")

    def test_actual_mcp_protocol_and_permissions(self):
        async def run():
            async with Client(mcp) as client:
                result = await client.call_tool("lookup_station", {"place": "강남역"})
                self.assertFalse(result.is_error)
                self.assertIn("신분당선", result.content[0].text)
        asyncio.run(asyncio.wait_for(run(), timeout=15))
        self.assertTrue(is_allowed("intake_agent", "lookup_station"))
        self.assertFalse(is_allowed("intake_agent", "publish_notice"))

    def test_enrichment_refresh_and_no_duplicate_lookup(self):
        def call(caller, tool, args, **kwargs):
            return {"ok": True, "data": lookup_station(args["place"])}
        with patch("agents.lost_intake.call_tool", side_effect=call) as tool:
            state = {**new_state(), "message": "강남역에서 지갑 분실"}
            state.update(extract_information(state, lambda *_: {"place": "강남역 2번 출구"}))
            self.assertEqual(state["fields"]["place"], "강남역 2번 출구")
            self.assertEqual(state["fields"]["location"]["stations"][0]["lines"], ["2호선", "신분당선"])
            state.update(extract_information(state, lambda *_: {"color": "검정", "location": {"fake": True}}))
            self.assertEqual(tool.call_count, 1)
            state.update(extract_information(state, lambda *_: {"place": "잠실역"}))
            self.assertEqual(state["fields"]["location"]["stations"][0]["station_name"], "잠실")
            state.update(extract_information(state, lambda *_: {"place": "집 앞"}))
            self.assertEqual(state["fields"]["location"]["stations"], [])
            state.update(extract_information(state, lambda *_: {"place": "확인 불가"}))
            self.assertNotIn("location", state["fields"])
            self.assertEqual(tool.call_count, 3)

    def test_failure_keeps_report_and_location_is_not_llm_generated(self):
        fields = {"item_name": "지갑", "lost_date": "2026-11-29", "place": "강남역",
                  "color": "검정", "public_features": "가죽", "private_features": "별 각인"}
        with patch("agents.lost_intake.call_tool", side_effect=TimeoutError):
            turn = handle_message({}, "전체 정보", extract=lambda *_: fields)
        turn = handle_message(turn.state, "없음")
        self.assertEqual(turn.state["stage"], "confirming")
        report = LostReport.model_validate(turn.state["fields"])
        self.assertEqual(report.place, "강남역")
        self.assertEqual(report.location.status, "unavailable")
        self.assertIn("조회 불가", turn.answer["text"])
        self.assertNotIn("별 각인", turn.answer["text"])
        self.assertNotIn("location", ExtractedFields.model_fields)


if __name__ == "__main__":
    unittest.main()
