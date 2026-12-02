"""Telegram API는 가짜 응답, DB는 임시 스키마로 검증한다."""
import os
import asyncio
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agents.lost_intake import handle_message
from app import intake_store as common, telegram, telegram_store as store


def update(number, text="/start", user=42, data=None, chat_type="private"):
    message = {"chat": {"id": user, "type": chat_type}, "from": {"id": user}, "text": text}
    if data is not None:
        return {"update_id": number, "callback_query": {"id": str(number), "from": {"id": user},
                "message": message, "data": data}}
    return {"update_id": number, "message": message}


class TelegramTests(unittest.TestCase):
    def test_private_chat_commands_and_callback_token(self):
        self.assertEqual(telegram.parse_update(update(1, "/start payload"))["message"], "분실물 접수")
        self.assertEqual(telegram.parse_update(update(2, "/cancel@lost_bot"))["message"], "접수 취소")
        self.assertIsNone(telegram.parse_update(update(3, chat_type="group")))
        self.assertIsNone(telegram.parse_update(update(4, data="confirm:invalid")))
        token = "a" * 32
        parsed = telegram.parse_update(update(5, data="confirm:" + token))
        self.assertEqual(parsed["extra"], {"confirm_token": token})
        forged = update(6, data="new")
        forged["callback_query"]["from"]["id"] = 99
        self.assertIsNone(telegram.parse_update(forged))

    def test_long_unicode_response_and_confirmation_buttons(self):
        api = telegram.TelegramAPI("123:test")
        self.addCleanup(api.close)
        api.call = Mock()
        text = "😀" * 4100
        api.send(42, {"text": text, "buttons": [
            {"label": "접수하기", "extra": {"confirm_token": "a" * 32}}, {"label": "수정하기"}]})
        calls = api.call.call_args_list
        self.assertEqual("".join(c.kwargs["text"] for c in calls), text)
        for call in calls:
            self.assertLessEqual(len(call.kwargs["text"].encode("utf-16-le")) // 2, 4096)
        self.assertNotIn("reply_markup", calls[0].kwargs)
        buttons = calls[-1].kwargs["reply_markup"]["inline_keyboard"]
        self.assertEqual(buttons[0][0]["callback_data"], "confirm:" + "a" * 32)
        self.assertLessEqual(len(buttons[0][0]["callback_data"].encode()), 64)

    def test_api_errors_do_not_expose_token_or_response(self):
        api = telegram.TelegramAPI("123:secret")
        self.addCleanup(api.close)
        api.client.post = Mock(return_value=httpx.Response(429, json={"ok": False,
            "description": "private text", "error_code": 429, "parameters": {"retry_after": 8}}))
        with self.assertRaises(telegram.TelegramError) as caught:
            api.call("getUpdates")
        self.assertEqual(caught.exception.retry_after, 8)
        self.assertNotIn("secret", str(caught.exception))
        self.assertNotIn("private text", str(caught.exception))


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL 설정 필요")
class TelegramDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.url = os.environ["TEST_DATABASE_URL"]
        self.schema = "test_telegram_" + uuid4().hex
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        env = patch.dict(os.environ, {"DATABASE_URL": make_conninfo(self.url, options=f"-c search_path={self.schema}")})
        env.start()
        self.addCleanup(env.stop)
        self.fields = {"item_name": "지갑", "lost_date": "2026-11-29", "place": "확인 불가",
                       "color": "블랙(검정)색", "public_features": "가죽", "private_features": "별 각인"}
        def handle(state, message, extra):
            values = self.fields if message == "전체 정보" else {"color": "남색"} if message == "남색" else {}
            return handle_message(state, message, extra, extract=lambda *_: values)
        fake = patch("app.telegram.handle_message", side_effect=handle)
        self.handle = fake.start()
        self.addCleanup(fake.stop)
        self.api, self.bot = Mock(), "telegram:123"
        store.initialize()

    def drop_schema(self):
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def send(self, number, text="/start", **kwargs):
        telegram.process_update(self.api, self.bot, update(number, text, **kwargs))
        return self.api.send.call_args.args[1]

    def test_edit_confirm_duplicates_and_restart(self):
        self.assertIn("특이사항", self.send(1, "전체 정보")["text"])
        answer = self.send(2, "없음")
        self.assertNotIn("별 각인", answer["text"])
        old = answer["buttons"][0]["extra"]["confirm_token"]
        self.send(3, data="edit")
        self.send(4, "남색")
        stale = self.send(5, data="confirm:" + old)
        self.assertIn("접수할까요", stale["text"])
        token = stale["buttons"][0]["extra"]["confirm_token"]
        answer = self.send(6, data="confirm:" + token)
        self.assertIn("L-000001", answer["text"])
        count = self.handle.call_count
        self.send(6, data="confirm:" + token)
        self.assertEqual(self.handle.call_count, count)
        self.send(7, data="confirm:" + token)
        store.initialize()
        self.assertIn("L-000001", self.send(8, "/status")["text"])
        with common.connect() as conn:
            rows = conn.execute("SELECT * FROM lost_reports").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["fields"]["color"], "다크블루(어두운파랑)색")
            self.assertEqual(rows[0]["fields"]["private_features"], "별 각인")
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM kakao_intake_sessions").fetchone()["n"], 0)
        self.assertNotIn("L-000001", self.send(9, "/status", user=99)["text"])

    def test_start_then_description_only_asks_for_missing_information(self):
        initial = self.send(1, "/start")
        self.assertNotIn("어떤 물건", initial["text"])
        self.assertEqual(store.session(self.bot, "42")["state"]["asked_field"], "item_name")
        self.api.call.assert_not_called()
        fields = {"item_name": "지갑", "lost_date": "2026-11-29", "place": "강남역", "color": "블랙(검정)색"}
        self.handle.side_effect = lambda state, message, extra: handle_message(
            state, message, extra, extract=lambda *_: fields)
        with patch("agents.lost_intake.call_tool", return_value={"ok": True, "data": {
                "query": "강남역", "status": "not_found", "stations": [], "source": "test"}}):
            answer = self.send(2, "어제 강남역에서 검은색 지갑을 잃어버렸어요.")
        self.assertIn("특이사항", answer["text"])
        answer = self.send(3, "없음")
        self.assertIn("접수할까요", answer["text"])
        saved = store.session(self.bot, "42")["state"]
        self.assertEqual(saved["fields"]["item_name"], "지갑")
        self.assertIsNone(saved["asked_field"])
        resumed = self.send(4, "/start")
        self.assertIn("접수할까요", resumed["text"])
        self.assertEqual(store.session(self.bot, "42")["state"]["fields"], saved["fields"])

    def test_failure_preserves_state_cancel_and_new(self):
        self.send(1, "전체 정보")
        before = store.session(self.bot, "42")["state"]
        with patch("app.telegram.handle_message", side_effect=RuntimeError("private")):
            self.assertIn("이전 입력", self.send(2, "수정")["text"])
        self.assertEqual(store.session(self.bot, "42")["state"], before)
        self.send(3, "/cancel")
        self.assertEqual(store.session(self.bot, "42")["state"]["fields"], {})
        self.send(4, "/new")
        self.assertEqual(store.session(self.bot, "42")["state"]["asked_field"], "item_name")

    def test_send_failure_retries_saved_answer_without_reprocessing(self):
        self.api.send.side_effect = [httpx.ConnectError("synthetic"), None]
        async def exercise():
            poller = telegram.AsyncPoller(self.api, self.bot)
            poller.submit([update(20, "전체 정보")])
            await asyncio.wait_for(asyncio.gather(*poller.tasks.values()), timeout=10)
            await poller.acknowledge()
        asyncio.run(exercise())
        self.assertEqual(self.handle.call_count, 1)
        self.assertEqual(store.offset(self.bot), 21)

    def test_blocked_user_does_not_block_other_updates(self):
        self.api.call.return_value = [update(30, "/help"), update(31, "/help", user=99)]
        self.api.send.side_effect = [telegram.TelegramError(403), None]
        async def exercise():
            poller = telegram.AsyncPoller(self.api, self.bot)
            await poller.poll_once()
            await asyncio.gather(*poller.tasks.values())
            await poller.acknowledge()
        asyncio.run(exercise())
        self.assertEqual(store.offset(self.bot), 32)
        self.assertEqual(self.api.send.call_count, 2)

    def test_invalid_report_rolls_back_all_writes(self):
        from agents.lost_intake import Turn, new_state
        from pydantic import ValidationError
        turn = Turn(new_state(), {"text": "완료"}, submit=True)
        with self.assertRaises(ValidationError):
            store.save(self.bot, 1, "42", turn.answer, turn)
        self.assertIsNone(store.previous_reply(self.bot, 1))
        self.assertIsNone(store.session(self.bot, "42"))

    def test_bot_lock_prevents_duplicate_poller(self):
        with store.bot_lock(self.bot):
            with self.assertRaises(RuntimeError):
                with store.bot_lock(self.bot):
                    self.fail("중복 폴러 허용")
            with store.bot_lock("telegram:456"):
                pass
        with store.bot_lock(self.bot):
            pass

    def test_non_text_and_group_input_do_not_change_state(self):
        self.assertIn("텍스트", self.send(1, "")["text"])
        self.assertIn("2,000", self.send(2, "x" * 2001)["text"])
        self.send(3, "전체 정보", chat_type="group")
        self.handle.assert_not_called()
        self.assertIsNone(store.session(self.bot, "42"))


if __name__ == "__main__":
    unittest.main()
