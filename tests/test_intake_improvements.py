"""동시 사용자 처리, 날짜 재입력, 장소 보완과 결과 페이지 회귀 테스트."""
import asyncio
from datetime import datetime, timedelta
import threading
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from agents.lost_intake import handle_message, new_state
from agents.lost_schema import LostReport
from app import telegram
from app.intake_search import is_search_message, search_turn
from app.kakao import kakao_response
from test_telegram import update

FIELDS = {"item_name": "지갑", "lost_date": "2026-11-29", "place": "강남역", "color": "블랙(검정)색"}


def submitted():
    return {**new_state(), "stage": "submitted", "report_id": "L-000001", "fields": dict(FIELDS)}


def results(count=12):
    return {"mode": "text", "notices": [
        {"notice_id": f"F-{i:03d}", "item_name": "지갑", "date": "2026-11-30",
         "place": "강남역", "org": "경찰서", "private": "제외할 정보"} for i in range(count)]}


class IntakeImprovementTests(unittest.TestCase):
    def test_future_date_returns_to_date_question_then_can_confirm(self):
        today = datetime.now(ZoneInfo("Asia/Seoul")).date()
        fields = {**FIELDS, "lost_date": (today + timedelta(days=1)).isoformat()}
        with self.assertRaises(ValidationError):
            LostReport(**fields)
        self.assertEqual(LostReport(**{**fields, "lost_date": today}).lost_date, today)
        state = {**new_state(), "fields": fields, "stage": "confirming", "confirm_token": "old"}
        turn = handle_message(state, "접수하기", {"confirm_token": "old"}, extract=lambda *_: {})
        self.assertEqual(turn.state["stage"], "collecting")
        self.assertEqual(turn.state["asked_field"], "lost_date")
        self.assertIn("미래 날짜", turn.answer["text"])
        self.assertIsNone(turn.state["confirm_token"])
        self.assertFalse(turn.submit)
        corrected = handle_message(turn.state, "오늘", extract=lambda *_: {"lost_date": today.isoformat()})
        self.assertEqual(corrected.state["asked_field"], "special_notes")
        corrected = handle_message(corrected.state, "없음")
        self.assertEqual(corrected.state["stage"], "confirming")
        self.assertEqual(corrected.state["fields"]["place"], FIELDS["place"])
        done = handle_message(corrected.state, "접수하기", {"confirm_token": corrected.state["confirm_token"]})
        self.assertTrue(done.submit)

    def test_unknown_place_is_requested_before_search_and_preserves_report(self):
        state = submitted()
        state["fields"]["place"] = "확인 불가"
        with patch("app.intake_search.search", return_value=results()) as search:
            waiting = search_turn(state, bot_id="bot", user_id="u")
            self.assertTrue(waiting.state["search"]["awaiting_place"])
            again = search_turn(waiting.state, bot_id="bot", user_id="u", message="모름")
            search.assert_not_called()
            self.assertTrue(is_search_message(again.state, "강남역"))
            self.assertFalse(is_search_message(again.state, "새 접수"))
            found = search_turn(again.state, bot_id="bot", user_id="u", message="강남역")
            self.assertEqual(search.call_args.args[2], "강남역")
            self.assertEqual(found.state["fields"], state["fields"])
            self.assertEqual(found.state["report_id"], state["report_id"])
            self.assertFalse(found.submit)
            search_turn(found.state, bot_id="bot", user_id="u")
            self.assertEqual(search.call_args.args[2], "강남역")
            cancelled = search_turn(waiting.state, bot_id="bot", user_id="u", message="검색 취소")
            self.assertIsNone(cancelled.state["search"])
            self.assertEqual(cancelled.state["fields"], state["fields"])

    def test_added_place_survives_search_failure(self):
        state = submitted()
        state["fields"]["place"] = "모름"
        waiting = search_turn(state, bot_id="bot", user_id="u")
        with patch("app.intake_search.search", side_effect=RuntimeError):
            failed = search_turn(waiting.state, bot_id="bot", user_id="u", message="강남역")
        self.assertEqual(failed.state["search"]["place"], "강남역")
        self.assertEqual(failed.state["fields"], state["fields"])

    def test_pagination_cached_repeatable_and_old_buttons_rejected(self):
        with patch("app.intake_search.search", return_value=results()) as search:
            first = search_turn(submitted(), bot_id="bot", user_id="u")
            self.assertIn("F-004", first.answer["text"])
            self.assertNotIn("F-005", first.answer["text"])
            self.assertNotIn("private", str(first.state["search"]))
            extra = first.answer["buttons"][0]["extra"]
            second = search_turn(first.state, bot_id="bot", user_id="u", message="다음 결과", extra=extra)
            repeated = search_turn(second.state, bot_id="bot", user_id="u", message="다음 결과", extra=extra)
            self.assertEqual(second.answer, repeated.answer)
            self.assertIn("F-005", second.answer["text"])
            self.assertNotIn("F-010", second.answer["text"])
            last = search_turn(second.state, bot_id="bot", user_id="u", message="다음 결과")
            self.assertIn("F-011", last.answer["text"])
            self.assertNotIn("다음 결과", [b["label"] for b in last.answer["buttons"]])
            search.assert_called_once()
            refreshed = search_turn(last.state, bot_id="bot", user_id="u")
            stale = search_turn(refreshed.state, bot_id="bot", user_id="u", message="다음 결과", extra=extra)
            self.assertIn("이전 검색", stale.answer["text"])
            self.assertEqual(stale.state, refreshed.state)

    def test_channel_page_buttons_round_trip(self):
        with patch("app.intake_search.search", return_value=results()):
            first = search_turn(submitted(), bot_id="bot", user_id="u")
        api = telegram.TelegramAPI("123:test")
        self.addCleanup(api.close)
        api.call = Mock()
        api.send(42, first.answer)
        data = api.call.call_args.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.assertLessEqual(len(data.encode()), 64)
        parsed = telegram.parse_update(update(1, data=data))
        self.assertEqual(parsed["extra"], first.answer["buttons"][0]["extra"])
        quick = kakao_response(first.answer)["template"]["quickReplies"][0]
        self.assertEqual(quick["extra"], parsed["extra"])


class AsyncPollingTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_search_allows_later_user_and_preserves_order_and_offset(self):
        started, release, helped = threading.Event(), threading.Event(), threading.Event()
        calls = []
        def process(api, bot_id, incoming):
            number = incoming["update_id"]
            calls.append(number)
            if number == 1:
                started.set()
                if not release.wait(10):
                    raise AssertionError("검색 해제 시간 초과")
            if number == 3:
                helped.set()
        api = Mock()
        one, two, three = update(1, "습득물 검색"), update(2, "/new"), update(3, "/help", user=99)
        api.call.side_effect = [[one], [one, two, three]]
        with patch("app.telegram.process_update", side_effect=process), \
                patch("app.telegram.store.offset", return_value=0), patch("app.telegram.store.advance") as advance:
            poller = telegram.AsyncPoller(api, "bot")
            try:
                await poller.poll_once()
                self.assertTrue(started.is_set())
                await poller.poll_once()
                self.assertTrue(await asyncio.to_thread(helped.wait, 2))
                self.assertEqual(calls, [1, 3])
                advance.assert_not_called()
                poller.submit([one, two, three])
                self.assertEqual(len(poller.tasks), 3)
            finally:
                release.set()
                await asyncio.wait_for(asyncio.gather(*poller.tasks.values()), 5)
            await poller.acknowledge()
            self.assertEqual(calls, [1, 3, 2])
            advance.assert_called_once_with("bot", 4)
            self.assertEqual(poller.tasks, {})
            self.assertEqual(poller.tails, {})

    async def test_transient_failure_retries_before_same_user_next_message(self):
        calls = []
        def process(api, bot_id, incoming):
            calls.append(incoming["update_id"])
            if len(calls) == 1:
                raise telegram.TelegramError(429, retry_after=1)
        with patch("app.telegram.process_update", side_effect=process), patch("app.telegram.store.advance"):
            poller = telegram.AsyncPoller(Mock(), "bot")
            poller.submit([update(1), update(2)])
            await asyncio.wait_for(asyncio.gather(*poller.tasks.values()), 5)
            await poller.acknowledge()
        self.assertEqual(calls, [1, 1, 2])
