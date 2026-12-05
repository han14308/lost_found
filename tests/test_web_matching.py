"""웹 폼과 루트 검색 사이의 입력·순위·오류 처리 계약을 검증한다."""
import unittest
from datetime import date
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.routes.search import router
from app.search import SearchBlocked

FORM = {"item_name": "지갑", "lost_date": "2026-11-29", "place": "강남역",
        "color": "블랙(검정)색", "special_notes": "파란 키링"}

class WebMatchingTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def test_web_runs_local_search_and_preserves_ranking(self):
        result = {"mode": "text", "notices": [{"notice_id": "F-2"}, {"notice_id": "F-1"}],
                  "search_status": "fallback"}
        with patch("app.routes.search.search", return_value=result) as search, patch("app.intake_search.httpx.post") as post:
            response = self.client.post("/api/search", data=FORM)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), result)
        search.assert_called_once_with("지갑", date(2026, 11, 29), "강남역",
                                       color=FORM["color"], special_notes="파란 키링")
        post.assert_not_called()

    def test_notes_are_optional_but_bounded(self):
        with patch("app.routes.search.search", return_value={"mode": "text", "notices": []}) as search:
            for notes in (None, "", "   "):
                form = {k: v for k, v in FORM.items() if k != "special_notes"}
                if notes is not None:
                    form["special_notes"] = notes
                self.assertEqual(self.client.post("/api/search", data=form).status_code, 200)
            self.assertEqual(search.call_count, 3)
            search.reset_mock()
            for form in ({**FORM, "special_notes": "가" * 401}, {**FORM, "lost_date": "2099-01-01"}):
                self.assertEqual(self.client.post("/api/search", data=form).status_code, 422)
            search.assert_not_called()

    def test_search_failures_do_not_leak_details(self):
        for error, expected in ((SearchBlocked("private detail"), 422), (RuntimeError("private detail"), 503)):
            with self.subTest(error=type(error).__name__), patch("app.routes.search.search", side_effect=error):
                response = self.client.post("/api/search", data=FORM)
                self.assertEqual(response.status_code, expected)
                self.assertNotIn("private detail", response.text)

    def test_photos_are_rejected_before_search(self):
        with patch("app.routes.search.search") as search:
            response = self.client.post("/api/search", data=FORM, files={"photo": ("photo.jpg", b"image", "image/jpeg")})
        self.assertEqual(response.status_code, 422)
        search.assert_not_called()
