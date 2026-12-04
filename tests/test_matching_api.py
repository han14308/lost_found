"""분실자 검색은 허용된 텍스트 검색 입력만 전달한다."""
from datetime import date
import unittest
from unittest.mock import patch
import httpx
from agents.lost_intake import new_state
from app.intake_search import search, search_turn

FIELDS = {"item_name": "지갑", "lost_date": "2026-11-30", "place": "강남역", "color": "블랙(검정)색"}

class MatchingAPITests(unittest.TestCase):
    def test_search_sends_only_four_text_fields(self):
        response = httpx.Response(200, json={"mode": "text", "notices": []}, request=httpx.Request("POST", "http://matching/api/search"))
        with patch("app.intake_search.httpx.post", return_value=response) as post:
            search("지갑", date(2026, 11, 30), "강남역", color=FIELDS["color"])
        self.assertNotIn("files", post.call_args.kwargs)
        self.assertEqual(post.call_args.kwargs["data"], FIELDS)
        self.assertFalse(post.call_args.kwargs["follow_redirects"])

    def test_only_approved_notes_are_sent_with_confirmed_report(self):
        state = {**new_state(), "stage": "submitted", "report_id": "L-000001",
                 "fields": {**FIELDS, "photo": "a" * 32, "special_notes": "파란 키링, 각인 문구 비공개", "private_features": "비공개 문구"}}
        with patch("app.intake_search.search", return_value={"mode": "text", "notices": []}) as invoke:
            turn = search_turn(state, bot_id="telegram:1", user_id="42")
        invoke.assert_called_once_with("지갑", date(2026, 11, 30), "강남역",
                                       color=FIELDS["color"], special_notes="파란 키링")
        self.assertEqual(turn.state["fields"], state["fields"])
        self.assertFalse(turn.submit)

    def test_http_failure_preserves_report(self):
        state = {**new_state(), "stage": "submitted", "fields": dict(FIELDS)}
        with patch("app.intake_search.httpx.post", side_effect=httpx.ReadTimeout("timeout")):
            turn = search_turn(state, bot_id="bot", user_id="user")
        self.assertEqual(turn.state, state)
        self.assertIn("접수는 저장", turn.answer["text"])

    def test_search_before_confirmation_does_not_call_matching(self):
        with patch("app.intake_search.search") as invoke:
            turn = search_turn(new_state(), bot_id="bot", user_id="user")
        invoke.assert_not_called()
        self.assertIn("확정", turn.answer["text"])
