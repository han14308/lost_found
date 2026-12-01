"""웹 폼에서 실제 HTTP 어댑터까지의 매칭 계약을 검증한다."""
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes.search import router


FORM = {"item_name": "지갑", "lost_date": "2026-11-29", "place": "강남역",
        "color": "블랙(검정)색", "special_notes": "파란 키링"}


class WebMatchingTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def response(self, status, body):
        return httpx.Response(status, json=body,
                              request=httpx.Request("POST", "http://matching/api/search"))

    def test_web_posts_five_fields_and_preserves_matching_order(self):
        result = {"notices": [{"notice_id": "F-2", "similarity": 0.9},
                              {"notice_id": "F-1", "similarity": None}], "embedding_failed": True}
        with patch("app.intake_search.httpx.post", return_value=self.response(200, result)) as post:
            response = self.client.post("/api/search", data=FORM)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), result)
        self.assertEqual(post.call_args.kwargs["data"], FORM)
        self.assertNotIn("files", post.call_args.kwargs)

    def test_invalid_notes_and_future_date_never_reach_matching(self):
        invalid = [{k: v for k, v in FORM.items() if k != "special_notes"}]
        invalid += [{**FORM, "special_notes": x} for x in ("", "   ", "가" * 401)]
        invalid += [{**FORM, "lost_date": "2099-01-01"}]
        with patch("app.intake_search.httpx.post") as post:
            for form in invalid:
                with self.subTest(form=form):
                    self.assertEqual(self.client.post("/api/search", data=form).status_code, 422)
            post.assert_not_called()

    def test_upstream_failures_are_reported_without_leaking_details(self):
        for status, expected in ((422, 422), (500, 503), (503, 503)):
            with self.subTest(status=status), patch("app.intake_search.httpx.post",
                    return_value=self.response(status, {"detail": "private upstream details"})):
                response = self.client.post("/api/search", data=FORM)
                self.assertEqual(response.status_code, expected)
                self.assertNotIn("private", response.text)
        for error, status in ((httpx.ConnectError("private"), 503), (httpx.ReadTimeout("private"), 504)):
            with patch("app.intake_search.httpx.post", side_effect=error):
                response = self.client.post("/api/search", data=FORM)
                self.assertEqual(response.status_code, status)
                self.assertNotIn("private", response.text)

    def test_malformed_matching_response_returns_gateway_error(self):
        with patch("app.intake_search.httpx.post", return_value=self.response(200, {"notices": None})):
            self.assertEqual(self.client.post("/api/search", data=FORM).status_code, 502)
