"""봇 입력을 matching의 기존 HTTP 계약에 전달하고 사진 접근 범위를 검증한다."""
from datetime import date
import unittest
from unittest.mock import patch

import httpx

from agents.lost_intake import new_state
from app.intake_photos import Photo
from app.intake_search import search, search_turn

FIELDS = {"item_name": "지갑", "lost_date": "2026-11-30", "place": "강남역", "color": "블랙(검정)색"}
PHOTO = Photo("a" * 32, b"validated-jpeg")


class MatchingAPITests(unittest.TestCase):
    def test_multipart_contains_four_fields_and_original_attachment(self):
        requests = []
        def receive(request):
            requests.append(request)
            return httpx.Response(200, json={"mode": "photo_filter", "notices": []})
        def send(url, **kwargs):
            kwargs.pop("trust_env")
            return client.post(url, **kwargs)
        with httpx.Client(transport=httpx.MockTransport(receive)) as client, \
                patch.dict("os.environ", {"MATCHING_API_URL": "http://matching:8002/"}), \
                patch("app.intake_search.httpx.post", side_effect=send):
            result = search("지갑", date(2026, 11, 30), "강남역", color=FIELDS["color"], photo=PHOTO)
        self.assertEqual(result["mode"], "photo_filter")
        request, = requests
        self.assertEqual(str(request.url), "http://matching:8002/api/search")
        body = request.content
        for key, value in FIELDS.items():
            self.assertIn(f'name="{key}"'.encode(), body)
            self.assertIn(value.encode(), body)
        self.assertIn(b'name="photo"; filename="photo.jpg"', body)
        self.assertIn(PHOTO.data, body)
        self.assertNotIn(PHOTO.id.encode(), body)

    def test_text_search_omits_photo_part(self):
        response = httpx.Response(200, json={"mode": "text", "notices": []}, request=httpx.Request("POST", "http://matching/api/search"))
        with patch("app.intake_search.httpx.post", return_value=response) as post:
            search("지갑", date(2026,11,30), "강남역", color=FIELDS["color"])
        self.assertIsNone(post.call_args.kwargs["files"])
        self.assertEqual(post.call_args.kwargs["data"], FIELDS)
        self.assertFalse(post.call_args.kwargs["follow_redirects"])

    def test_photo_owner_identity_is_taken_from_channel_and_private_fields_are_excluded(self):
        state = {**new_state(), "stage": "submitted", "report_id": "L-000001",
                 "fields": {**FIELDS, "photo": PHOTO.id, "private_features": "비공개 문구"}}
        with patch("app.intake_search.report_photo", return_value=PHOTO) as load, \
                patch("app.intake_search.search", return_value={"mode": "photo_fallback", "notices": []}) as invoke:
            turn = search_turn(state, bot_id="telegram:1", user_id="42")
        load.assert_called_once_with("telegram:1", "42", state["draft_id"], PHOTO.id)
        self.assertIs(invoke.call_args.kwargs["photo"], PHOTO)
        self.assertNotIn("비공개 문구", str(invoke.call_args))
        self.assertIn("사진을 판독하지 못해", turn.answer["text"])
        self.assertEqual(turn.state["fields"], state["fields"])
        self.assertEqual(turn.state["draft_id"], state["draft_id"])
        self.assertFalse(turn.submit)

    def test_missing_or_foreign_photo_does_not_send_search_request(self):
        state = {**new_state(), "stage": "submitted", "fields": {**FIELDS, "photo": PHOTO.id}}
        with patch("app.intake_search.report_photo", side_effect=ValueError), patch("app.intake_search.search") as invoke:
            turn = search_turn(state, bot_id="bot", user_id="user")
        invoke.assert_not_called()
        self.assertIn("접수는 저장", turn.answer["text"])
        self.assertEqual(turn.state, state)

    def test_http_failure_does_not_change_confirmed_report(self):
        state = {**new_state(), "stage": "submitted", "fields": dict(FIELDS)}
        response = httpx.Response(503, request=httpx.Request("POST", "http://matching/api/search"))
        for failure in (response, httpx.ReadTimeout("timeout")):
            with patch("app.intake_search.httpx.post", **(
                    {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure})):
                turn = search_turn(state, bot_id="bot", user_id="user")
            self.assertEqual(turn.state, state)
            self.assertIn("접수는 저장", turn.answer["text"])

    def test_search_before_confirmation_does_not_call_matching(self):
        with patch("app.intake_search.search") as invoke:
            turn = search_turn(new_state(), bot_id="bot", user_id="user")
        invoke.assert_not_called()
        self.assertIn("확정", turn.answer["text"])
