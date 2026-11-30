import os
from io import BytesIO
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from agents.lost_intake import handle_message
from agents.lost_schema import LostReport
from app import intake_store as store, telegram, telegram_store
from app.intake_photos import PhotoError, analyze_photo, attach_photo, decode_photo, download_photo, kakao_photo_url
from app.routes.lost_reports import router


def png():
    output = BytesIO()
    Image.new("RGB", (24, 16), "blue").save(output, format="PNG")
    return output.getvalue()


FIELDS = {"item_name": "지갑", "lost_date": "2026-11-30", "place": "확인 불가", "color": "블랙(검정)색"}


def handle(state, message, extra=None):
    return handle_message(state, message, extra, extract=lambda *_: FIELDS if message == "설명" else {})


class PhotoTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("app.intake_photos.analyze_photo", return_value={}))

    def test_missing_color_is_asked_before_confirmation(self):
        fields = {key: value for key, value in FIELDS.items() if key != "color"}
        turn = handle_message({}, "지갑 분실", extract=lambda *_: fields)
        self.assertEqual(turn.state["asked_field"], "color")
        self.assertFalse(turn.submit)
        answered = handle_message(turn.state, "파란색", extract=lambda *_: {"color": "파란색"})
        self.assertEqual(answered.state["stage"], "confirming")
        self.assertEqual(answered.state["fields"]["color"], "블루(파랑)색")

    def test_image_validation_and_metadata_removal(self):
        source = Image.new("RGB", (24, 16))
        exif = Image.Exif()
        exif[270] = "private metadata"
        encoded = BytesIO()
        source.save(encoded, format="JPEG", exif=exif)
        photo = decode_photo(encoded.getvalue())
        with Image.open(BytesIO(photo.data)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertFalse(image.getexif())
        for bad in (b"", b"not an image", b"x" * (10 * 1024 * 1024 + 1)):
            with self.assertRaises(PhotoError):
                decode_photo(bad)

    def test_download_allowlist_redirect_and_size_limit(self):
        for url in ("https://localhost/a", "https://kakaocdn.net.evil.test/a",
                    "https://x.kakaocdn.net:444/a", "https://user@x.kakaocdn.net/a"):
            self.assertIsNone(kakao_photo_url(url))
        self.assertEqual(kakao_photo_url("http://secure.kakaocdn.net/img.jpg"),
                         "https://secure.kakaocdn.net/img.jpg")
        for response in (httpx.Response(302, headers={"Location": "http://127.0.0.1"}),
                         httpx.Response(200, content=b"x" * (10 * 1024 * 1024 + 1))):
            with httpx.Client(transport=httpx.MockTransport(lambda _: response)) as client:
                with self.assertRaises(PhotoError):
                    download_photo(client, "https://secure.kakaocdn.net/test")

    def test_photo_only_then_caption_replace_and_stale_confirm(self):
        first = attach_photo({}, decode_photo(png()), handler=handle)
        self.assertEqual(first.state["asked_field"], "item_name")
        ready = handle(first.state, "설명")
        old = ready.state["confirm_token"]
        replacement = attach_photo(ready.state, decode_photo(png()), handler=handle)
        self.assertNotEqual(first.state["fields"]["photo"], replacement.state["fields"]["photo"])
        self.assertFalse(handle(replacement.state, "접수하기", {"confirm_token": old}).submit)
        confirmed = handle(replacement.state, "접수하기", {"confirm_token": replacement.state["confirm_token"]})
        self.assertTrue(confirmed.submit)
        confirmed.state["report_id"] = "L-000001"
        self.assertIsNone(attach_photo(confirmed.state, decode_photo(png()), handler=handle).photo)
        self.assertEqual(LostReport.model_validate(replacement.state["fields"]).lost_date.isoformat(), "2026-11-30")

    def test_legacy_conversation_migrates_without_reinterpreting_relative_date(self):
        state = handle({}, "설명").state
        state["fields"] = {"item_name": "지갑", "lost_at": "2026-11-29 저녁", "lost_place": "확인 불가"}
        migrated = handle(state, "접수하기", {"confirm_token": state["confirm_token"]})
        self.assertFalse(migrated.submit)
        self.assertEqual(migrated.state["fields"]["lost_date"], "2026-11-29")
        state["fields"]["lost_at"] = "어제"
        unknown = handle(state, "시작")
        self.assertEqual(unknown.state["asked_field"], "lost_date")

    def test_telegram_largest_photo_caption_and_safe_download(self):
        update = {"message": {"from": {"id": 42}, "chat": {"id": 42, "type": "private"},
                  "caption": "지갑 사진", "photo": [{"file_id": "small", "width": 1, "height": 1},
                                                     {"file_id": "large", "width": 24, "height": 16}]}}
        parsed = telegram.parse_update(update)
        self.assertEqual(parsed["photo_id"], "large")
        self.assertEqual(parsed["message"], "지갑 사진")
        api = telegram.TelegramAPI("123:test")
        api.client.close()
        requests = []
        def respond(request):
            requests.append(request)
            if request.url.path.endswith("getFile"):
                return httpx.Response(200, json={"ok": True, "result": {"file_path": "photos/a.jpg"}})
            return httpx.Response(200, content=png())
        api.client = httpx.Client(base_url="https://api.telegram.org/bot123:test/", transport=httpx.MockTransport(respond))
        self.addCleanup(api.close)
        self.assertEqual(api.photo("large").mime, "image/jpeg")
        self.assertEqual(requests[1].url.path, "/file/bot123:test/photos/a.jpg")


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL 필요")
class PhotoDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("app.intake_photos.analyze_photo", return_value={}))
        self.enterContext(patch("app.routes.lost_reports.analyze_photo", return_value={}))
        self.url = os.environ["TEST_DATABASE_URL"]
        self.schema = "test_photos_" + uuid4().hex
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.cleanup_schema)
        env = patch.dict(os.environ, {"DATABASE_URL": make_conninfo(self.url, options=f"-c search_path={self.schema}"),
                                     "KAKAO_SKILL_SECRET": "test-secret", "KAKAO_BOT_ID": "test-bot"})
        env.start()
        self.addCleanup(env.stop)
        telegram_store.initialize()

    def cleanup_schema(self):
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def test_all_photo_entrypoints_call_matching_and_persist_extracted_fields(self):
        from app.kakao import app as kakao_app
        from app import matching_photo
        web_app = FastAPI()
        web_app.include_router(router)
        api = Mock()
        api.photo.side_effect = lambda _: decode_photo(png())
        with patch("app.intake_photos.analyze_photo", wraps=analyze_photo), \
                patch("app.routes.lost_reports.analyze_photo", wraps=analyze_photo), \
                patch.object(matching_photo, "photo_conditions", return_value=(
                    "지갑", None, "블랙(검정)색", {"재질": "가죽"})) as analysis, \
                patch("app.telegram.handle_message", side_effect=handle), \
                patch("app.kakao.handle_message", side_effect=handle), \
                patch("app.kakao.download_photo", side_effect=lambda *_: decode_photo(png())):
            with TestClient(web_app) as client:
                result = client.post("/api/lost-reports", data={**FIELDS, "color": "블루(파랑)색"},
                    files={"photo": ("photo.png", png(), "image/png")})
                self.assertEqual(result.status_code, 201)
            telegram.process_update(api, "telegram:analysis", {"update_id": 1, "message": {
                "from": {"id": 42}, "chat": {"id": 42, "type": "private"},
                "photo": [{"file_id": "photo", "width": 24, "height": 16}]}})
            with TestClient(kakao_app) as client:
                result = client.post("/kakao/skill", headers={"X-Skill-Key": "test-secret"}, json={
                    "bot": {"id": "test-bot"}, "userRequest": {"user": {"id": "photo-user"},
                    "utterance": "https://secure.kakaocdn.net/analysis.jpg"}})
                self.assertEqual(result.status_code, 200)
            self.assertEqual(analysis.call_count, 3)
        with store.connect() as conn:
            web_fields = conn.execute("SELECT fields FROM lost_reports").fetchone()["fields"]
            kakao_state = conn.execute("SELECT state FROM kakao_intake_sessions").fetchone()["state"]
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM intake_photos").fetchone()["n"], 3)
        self.assertEqual(web_fields["color"], "블루(파랑)색")
        self.assertEqual(web_fields["public_features"], "재질: 가죽")
        tg_state = telegram_store.session("telegram:analysis", "42")["state"]
        for state in (kakao_state, tg_state):
            self.assertEqual(state["fields"]["item_name"], "지갑")
            self.assertEqual(state["fields"]["color"], "블랙(검정)색")
            self.assertEqual(state["asked_field"], "lost_date")
            self.assertEqual(state["photo_fields"]["public_features"], "재질: 가죽")

    def test_form_schema_validation_optional_photo_and_storage(self):
        app = FastAPI()
        app.include_router(router)
        with TestClient(app) as client:
            schema = app.openapi()
            body = schema["paths"]["/api/lost-reports"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
            self.assertEqual(set(schema["components"]["schemas"][body.rsplit('/', 1)[-1]]["required"]),
                             {"item_name", "lost_date", "place", "color"})
            self.assertEqual(client.post("/api/lost-reports", data={
                key: value for key, value in FIELDS.items() if key != "color"}).status_code, 422)
            self.assertEqual(client.post("/api/lost-reports", data=FIELDS).status_code, 201)
            result = client.post("/api/lost-reports", data=FIELDS, files={"photo": ("../../a.png", png(), "image/png")})
            self.assertEqual(result.status_code, 201)
            self.assertTrue(result.json()["has_photo"])
            for changes in ({"lost_date": "어제"}, {"lost_date": "2026-02-30"}, {"place": " "},
                            {"color": " "}, {"color": "x" * 101}):
                self.assertEqual(client.post("/api/lost-reports", data={**FIELDS, **changes}).status_code, 422)
            self.assertEqual(client.post("/api/lost-reports", data=FIELDS,
                files={"photo": ("fake.jpg", b"bad", "image/jpeg")}).status_code, 422)
        with store.connect() as conn:
            reports = conn.execute("SELECT fields FROM lost_reports ORDER BY id").fetchall()
            photos = conn.execute("SELECT * FROM intake_photos").fetchall()
            self.assertEqual(len(reports), 2)
            self.assertEqual(len(photos), 1)
            self.assertEqual(reports[1]["fields"]["photo"], photos[0]["id"])
            self.assertEqual(reports[1]["fields"]["lost_date"], "2026-11-30")
            self.assertEqual(reports[1]["fields"]["color"], "블랙(검정)색")

    def test_telegram_photo_duplicate_replace_and_confirmation(self):
        api = Mock()
        api.photo.side_effect = lambda _: decode_photo(png())
        def update(n):
            return {"update_id": n, "message": {"from": {"id": 42}, "chat": {"id": 42, "type": "private"},
                    "caption": "설명", "photo": [{"file_id": "photo", "width": 24, "height": 16}]}}
        with patch("app.telegram.handle_message", side_effect=handle):
            telegram.process_update(api, "telegram:test", update(1))
            telegram.process_update(api, "telegram:test", update(1))
            self.assertEqual(api.photo.call_count, 1)
            telegram.process_update(api, "telegram:test", update(2))
        state = telegram_store.session("telegram:test", "42")["state"]
        turn = handle(state, "접수하기", {"confirm_token": state["confirm_token"]})
        telegram_store.save("telegram:test", 3, "42", turn.answer, turn)
        with store.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM intake_photos").fetchone()["n"], 1)
            self.assertEqual(conn.execute("SELECT fields FROM lost_reports").fetchone()["fields"]["photo"], state["fields"]["photo"])

    def test_kakao_native_and_plugin_photo_payloads(self):
        from app.kakao import app
        with TestClient(app) as client, patch("app.kakao.download_photo", side_effect=lambda *_: decode_photo(png())), \
                patch("app.kakao.handle_message", side_effect=handle):
            base = {"bot": {"id": "test-bot"}, "userRequest": {"user": {"id": "u"},
                    "utterance": "https://secure.kakaocdn.net/test.jpg"}}
            self.assertEqual(client.post("/kakao/skill", json=base, headers={"X-Skill-Key": "test-secret"}).status_code, 200)
            base["userRequest"]["utterance"] = "사진"
            base["action"] = {"params": {"secureimage": '{"privacyAgreement":"Y","secureUrls":"List(https://secure.kakaocdn.net/test.jpg)"}'}}
            client.post("/kakao/skill", json=base, headers={"X-Skill-Key": "test-secret"})
        with store.connect() as conn:
            state = conn.execute("SELECT state FROM kakao_intake_sessions").fetchone()["state"]
            photo = conn.execute("SELECT id FROM intake_photos").fetchone()
            self.assertEqual(state["fields"]["photo"], photo["id"])
            self.assertEqual(state["asked_field"], "item_name")


if __name__ == "__main__":
    unittest.main()
