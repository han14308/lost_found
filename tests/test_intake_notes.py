"""분실자 접수의 마지막 특이사항 질문과 사진 차단을 검증한다."""
import os
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents.lost_intake import handle_message, new_state
from app import intake_store as store, telegram, telegram_store
from app.routes.lost_reports import router

FIELDS = {"item_name": "지갑", "lost_date": "2026-11-30", "place": "확인 불가", "color": "블랙(검정)색"}


def handle(state, message, extra=None):
    return handle_message(state, message, extra, extract=lambda *_: FIELDS if message == "설명" else {})


class NotesTests(unittest.TestCase):
    def test_notes_are_last_then_summary_then_confirmation(self):
        turn = handle_message({}, "지갑 분실", extract=lambda *_: {"item_name": "지갑"})
        self.assertEqual(turn.state["asked_field"], "lost_date")
        turn = handle(turn.state, "설명")
        self.assertEqual(turn.state["asked_field"], "special_notes")
        self.assertIsNone(turn.state["confirm_token"])
        self.assertFalse(handle(turn.state, "접수하기").submit)
        with patch("agents.lost_intake.extract_fields", side_effect=AssertionError("특이사항에는 AI 불필요")):
            ready = handle(turn.state, "파란 키링이 달려 있어요")
        self.assertEqual(ready.state["fields"]["special_notes"], "파란 키링이 달려 있어요")
        self.assertEqual(ready.state["stage"], "confirming")
        self.assertNotIn("사진", ready.answer["text"])
        self.assertTrue(handle(ready.state, "접수하기", {"confirm_token": ready.state["confirm_token"]}).submit)

    def test_none_length_limit_edit_and_reset(self):
        turn = handle({}, "설명")
        invalid = handle(turn.state, "가" * 401)
        self.assertEqual(invalid.state["asked_field"], "special_notes")
        self.assertIsNone(invalid.state["confirm_token"])
        ready = handle(invalid.state, "특이사항 없음")
        self.assertEqual(ready.state["fields"]["special_notes"], "없음")
        old = ready.state["confirm_token"]
        editing = handle(ready.state, "수정하기")
        edited = handle_message(editing.state, "특이사항은 파란 키링으로 변경", extract=lambda *_: {"special_notes": "파란 키링"})
        self.assertEqual(edited.state["fields"]["special_notes"], "파란 키링")
        self.assertFalse(handle(edited.state, "접수하기", {"confirm_token": old}).submit)
        fresh = handle(edited.state, "새 접수")
        self.assertFalse(fresh.state["notes_checked"])
        self.assertNotIn("special_notes", fresh.state["fields"])

    def test_previously_mentioned_notes_are_checked_at_end_and_preserved(self):
        turn = handle_message({}, "전체 입력", extract=lambda *_: {**FIELDS, "special_notes": "키링"})
        self.assertEqual(turn.state["asked_field"], "special_notes")
        self.assertIn("더 추가", turn.answer["text"])
        self.assertEqual(handle(turn.state, "없음").state["fields"]["special_notes"], "키링")
        self.assertEqual(handle(turn.state, "모서리 닳음").state["fields"]["special_notes"], "키링\n모서리 닳음")

    def test_old_unfinished_confirmation_cannot_skip_notes(self):
        old = {**new_state(), "stage": "confirming", "fields": {**FIELDS, "photo": "a" * 32}, "confirm_token": "old"}
        old.pop("notes_checked")
        turn = handle(old, "접수하기", {"confirm_token": "old"})
        self.assertFalse(turn.submit)
        self.assertEqual(turn.state["asked_field"], "special_notes")
        ready = handle(turn.state, "없음")
        self.assertNotIn("사진", ready.answer["text"])


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL 필요")
class NotesDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.url = os.environ["TEST_DATABASE_URL"]
        self.schema = "test_notes_" + uuid4().hex
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.cleanup_schema)
        self.enterContext(patch.dict(os.environ, {
            "DATABASE_URL": make_conninfo(self.url, options=f"-c search_path={self.schema}"),
            "KAKAO_SKILL_SECRET": "test-secret", "KAKAO_BOT_ID": "test-bot"}))
        telegram_store.initialize()

    def cleanup_schema(self):
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def test_form_has_notes_without_photo_and_stores_notes(self):
        app = FastAPI()
        app.include_router(router)
        with TestClient(app) as client:
            schema = app.openapi()
            content = schema["paths"]["/api/lost-reports"]["post"]["requestBody"]["content"]
            ref = next(iter(content.values()))["schema"]["$ref"]
            properties = schema["components"]["schemas"][ref.rsplit("/", 1)[-1]]["properties"]
            self.assertIn("special_notes", properties)
            self.assertNotIn("photo", properties)
            self.assertEqual(client.post("/api/lost-reports", data=FIELDS).status_code, 201)
            result = client.post("/api/lost-reports", data={**FIELDS, "special_notes": "파란 키링"})
            self.assertEqual(result.status_code, 201)
            self.assertNotIn("has_photo", result.json())
            for changes in ({"special_notes": "가" * 401}, {"lost_date": "2099-01-01"}, {"place": " "}):
                self.assertEqual(client.post("/api/lost-reports", data={**FIELDS, **changes}).status_code, 422)
            self.assertEqual(client.post("/api/lost-reports", data=FIELDS,
                files={"photo": ("photo.jpg", b"image", "image/jpeg")}).status_code, 422)
        with store.connect() as conn:
            reports = conn.execute("SELECT fields FROM lost_reports ORDER BY id").fetchall()
            self.assertEqual([r["fields"]["special_notes"] for r in reports], ["없음", "파란 키링"])
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM intake_photos").fetchone()["n"], 0)

    def test_telegram_photo_rejected_notes_persist_and_confirm_once(self):
        from test_telegram import update
        api = Mock()
        with patch("app.telegram.handle_message", side_effect=handle):
            telegram.process_update(api, "telegram:test", update(1, "설명"))
            before = telegram_store.session("telegram:test", "42")["state"]
            photo = update(2)
            photo["message"]["photo"] = [{"file_id": "photo", "width": 24, "height": 16}]
            telegram.process_update(api, "telegram:test", photo)
            self.assertIn("사진 접수는 지원하지", api.send.call_args.args[1]["text"])
            self.assertEqual(telegram_store.session("telegram:test", "42")["state"], before)
            api.photo.assert_not_called()
            telegram.process_update(api, "telegram:test", update(3, "파란 키링"))
            saved = telegram_store.session("telegram:test", "42")["state"]
            telegram.process_update(api, "telegram:test", update(4, data="confirm:" + saved["confirm_token"]))
            telegram.process_update(api, "telegram:test", update(4, data="confirm:" + saved["confirm_token"]))
        with store.connect() as conn:
            rows = conn.execute("SELECT fields FROM lost_reports").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["fields"]["special_notes"], "파란 키링")
            self.assertNotIn("photo", rows[0]["fields"])

    def test_kakao_photo_rejected_and_notes_saved(self):
        from app.kakao import app
        def send(client, message, *, action=None):
            return client.post("/kakao/skill", headers={"X-Skill-Key": "test-secret"}, json={
                "bot": {"id": "test-bot"}, "userRequest": {"user": {"id": "u"}, "utterance": message},
                "action": action or {}})
        with TestClient(app) as client, patch("app.kakao.handle_message", side_effect=handle):
            for message, action in [("https://secure.kakaocdn.net/a.jpg", {}),
                                     ("사진", {"params": {"secureimage": "image payload"}})]:
                self.assertIn("사진 접수는 지원하지", send(client, message, action=action).text)
            self.assertIsNone(store.latest_reply("test-bot", "u"))
            send(client, "설명")
            self.assertIn("특이사항", store.latest_reply("test-bot", "u")["last_reply"]["text"])
            send(client, "특이사항 없음")
            answer = store.latest_reply("test-bot", "u")["last_reply"]
            send(client, "접수하기", action={"clientExtra": answer["buttons"][0]["extra"]})
        with store.connect() as conn:
            fields = conn.execute("SELECT fields FROM lost_reports").fetchone()["fields"]
            self.assertEqual(fields["special_notes"], "없음")
            self.assertNotIn("photo", fields)
