"""matching 계약과 봇 연결을 임시 PostgreSQL에서 검증한다."""
import os
import unittest
from datetime import date
from unittest.mock import Mock, patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents.categories import COLORS, color_label
from agents.lost_intake import new_state
from agents.lost_schema import LostReport
from app import intake_store, search, telegram, telegram_store
from app.intake_search import search_turn
from app.routes.search import router

FIELDS = {"item_name": "지갑", "lost_date": "2026-11-29", "place": "강남역", "color": "블랙(검정)색"}


class SearchContractTests(unittest.TestCase):
    def test_legacy_confirmed_report_is_searchable_without_changing_original(self):
        fields = {"item_name": "지갑", "lost_at": "2026-11-29 저녁", "lost_place": "강남역", "color": "검은색",
                  "category": "카드", "sub_category": "일반카드"}
        state = {**new_state(), "stage": "submitted", "report_id": "L-000001", "fields": fields.copy()}
        with patch("app.intake_search.search", return_value={"mode":"text", "notices":[]}) as invoke:
            turn = search_turn(state, bot_id="test-bot", user_id="u")
        invoke.assert_called_once_with("지갑", date(2026,11,29), "강남역", color="블랙(검정)색")
        self.assertEqual(turn.state["fields"], fields)
        self.assertFalse(turn.submit)

    def test_legacy_relative_date_is_not_reinterpreted_as_today(self):
        state = {**new_state(), "stage":"submitted", "report_id":"L-000001", "fields":{
            "item_name":"지갑", "lost_at":"어제", "lost_place":"강남역", "color":"검정"}}
        with patch("app.intake_search.search") as invoke:
            turn = search_turn(state, bot_id="test-bot", user_id="u")
        invoke.assert_not_called()
        self.assertIn("새 접수", turn.answer["text"])
        self.assertEqual(turn.state, state)

    def test_color_contract_and_bot_alias(self):
        self.assertEqual(color_label("검은색"), FIELDS["color"])
        self.assertIsNone(color_label("검정과 흰색"))
        self.assertEqual(LostReport(**{**FIELDS, "color": "검은색"}).color, FIELDS["color"])
        app = FastAPI()
        app.include_router(router)
        with TestClient(app) as client, patch("app.routes.search.search", return_value={"mode": "text", "notices": []}) as invoke:
            self.assertEqual(client.post("/api/search", data={**FIELDS, "special_notes": "파란 키링"}).json(), {"mode": "text", "notices": []})
            self.assertEqual(invoke.call_args.kwargs["color"], FIELDS["color"])
            self.assertEqual(invoke.call_args.kwargs["special_notes"], "파란 키링")
            for color in ("검은색", "확인 불가", ""):
                self.assertEqual(client.post("/api/search", data={**FIELDS, "special_notes": "없음", "color": color}).status_code, 422)
            self.assertEqual(client.post("/api/search", data={**FIELDS, "special_notes": "없음"},
                files={"photo": ("a.png", b"photo", "image/png")}).status_code, 422)
            self.assertEqual(invoke.call_count, 1)

    def test_search_failure_preserves_submitted_report_and_excludes_private_fields(self):
        state = {**new_state(), "stage": "submitted", "report_id": "L-000001",
                 "fields": {**FIELDS, "photo": "a" * 32, "private_features": "private detail"}}
        with patch("app.intake_search.search", side_effect=RuntimeError) as invoke:
            turn = search_turn(state, bot_id="test-bot", user_id="u")
        self.assertEqual(turn.state, state)
        self.assertFalse(turn.submit)
        self.assertIn("접수는 저장", turn.answer["text"])
        self.assertEqual(invoke.call_args.kwargs, {"color": FIELDS["color"]})
        self.assertNotIn("private detail", str(invoke.call_args))


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL 필요")
class SearchDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.url = os.environ["TEST_DATABASE_URL"]
        self.schema = "test_search_" + uuid4().hex
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.cleanup_schema)
        self.target = make_conninfo(self.url, options=f"-c search_path={self.schema}")
        env = patch.dict(os.environ, {"DATABASE_URL": self.target, "KAKAO_SKILL_SECRET": "test-secret", "KAKAO_BOT_ID": "test-bot"})
        env.start()
        self.addCleanup(env.stop)
        telegram_store.initialize()
        from mcp_server import lost_mcp
        with patch.object(lost_mcp, "DB_URL", self.target):
            lost_mcp.initialize()
        classify = patch("app.search.classify_name", return_value=("지갑", "카드지갑"))
        classify.start()
        self.addCleanup(classify.stop)
        self.search_api = self.enterContext(patch("app.intake_search.search", return_value={
            "mode": "text", "notices": [{"notice_id": "F-0002", "item_name": "지갑", "date": "2026-11-29",
                                          "place": "강남역", "org": "테스트 기관"}]}))

    def cleanup_schema(self):
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def seed(self):
        with intake_store.connect() as conn:
            for number, found, place, color, category in [
                (1,"2026-11-30","서울 강남역 2번 출구","검정","지갑"),
                (2,"2026-11-29","강남역","블랙(검정)색","지갑"),
                (3,"2026-11-28","강남역","검정","지갑"),
                (4,"2026-11-30","잠실역","검정","지갑"),
                (5,"2026-11-30","강남역","화이트(흰)색","지갑"),
                (6,"2026-11-30","강남역","검정","휴대폰")]:
                conn.execute("""INSERT INTO notices (notice_id,category,item_name,color,found_date,place,org,content,verify)
                    VALUES (%s,%s,'테스트 물품',%s,%s,%s,'테스트 기관','내용',%s)""",
                    (f"F-{number:04d}",category,color,date.fromisoformat(found),place,Jsonb({"private": "secret"})))

    def save_report_photo(self, state, bot_id, user_id):
        with intake_store.connect() as conn:
            conn.execute("INSERT INTO intake_photos (draft_id,id,bot_id,user_id,mime,data) VALUES (%s,%s,%s,%s,%s,%s)",
                         (state["draft_id"],state["fields"]["photo"],bot_id,user_id,"image/jpeg",b"validated-photo"))
            conn.execute("INSERT INTO lost_reports (draft_id,bot_id,user_id,fields) VALUES (%s,%s,%s,%s)",
                         (state["draft_id"],bot_id,user_id,Jsonb(state["fields"])))

    def test_sql_matching_preserves_date_and_place_without_color_or_category_filter(self):
        self.seed()
        with patch("app.search_vectors.vectors_for", side_effect=search.embeddings.EmbeddingError), \
                patch("app.search_reranker.score_pairs", side_effect=RuntimeError):
            result = search.search("테스트 물품", date(2026,11,29), "강남역", color=FIELDS["color"])
        self.assertEqual([n["notice_id"] for n in result["notices"]], ["F-0001", "F-0002", "F-0005", "F-0006"])
        self.assertNotIn("secret", str(result))
        self.assertEqual(result["mode"], "text")
        self.assertEqual(result["search_status"], "fallback")
        self.assertEqual(search.search("지갑", date(2026,12,1), "강남역", color=FIELDS["color"])["notices"], [])

    def test_index_follows_notice_create_rename_move_and_delete(self):
        notice_id = "F-LIVE"
        with intake_store.connect() as conn:
            conn.execute("""INSERT INTO notices (notice_id,category,item_name,color,found_date,place,org,content)
                         VALUES (%s,'휴대폰','에어팟 프로 2','검정','2026-11-30','강남역','테스트 기관','내용')""",
                         (notice_id,))
        with patch("app.search_vectors.vectors_for", side_effect=search.embeddings.EmbeddingError), \
                patch("app.search_reranker.score_pairs", return_value=[1]):
            query = lambda: search.search("에어팟 프로 2", date(2026,11,29), "강남역", color=FIELDS["color"])["notices"]
            self.assertEqual([n["notice_id"] for n in query()], [notice_id])
            with intake_store.connect() as conn:
                conn.execute("UPDATE notices SET item_name='장난감 자동차' WHERE notice_id=%s", (notice_id,))
            self.assertEqual(query(), [])
            with intake_store.connect() as conn:
                conn.execute("UPDATE notices SET item_name='에어팟 프로 2', place='잠실역' WHERE notice_id=%s", (notice_id,))
            self.assertEqual(query(), [])
            with intake_store.connect() as conn:
                conn.execute("UPDATE notices SET place='강남역' WHERE notice_id=%s", (notice_id,))
            self.assertEqual([n["notice_id"] for n in query()], [notice_id])
            with intake_store.connect() as conn:
                conn.execute("DELETE FROM notices WHERE notice_id=%s", (notice_id,))
            self.assertEqual(query(), [])

    def test_telegram_confirmed_search_does_not_duplicate_report(self):
        self.seed()
        state = {**new_state(), "stage": "submitted", "report_id": "L-000001", "fields": {**FIELDS, "photo": uuid4().hex}}
        self.save_report_photo(state, "telegram:test", "42")
        with intake_store.connect() as conn:
            conn.execute("INSERT INTO telegram_intake_sessions VALUES ('telegram:test','42',%s,%s)",
                         (Jsonb(state),Jsonb({"text":"접수 완료"})))
        api = Mock()
        update = {"update_id":1,"message":{"from":{"id":42},"chat":{"id":42,"type":"private"},"text":"습득물 검색"}}
        telegram.process_update(api,"telegram:test",update)
        self.assertIn("F-0002", api.send.call_args.args[1]["text"])
        self.assertNotIn("photo", self.search_api.call_args.kwargs)
        saved = telegram_store.session("telegram:test", "42")["state"]
        self.assertEqual(saved["fields"], state["fields"])
        self.assertEqual(saved["search"]["notices"][0]["notice_id"], "F-0002")
        with intake_store.connect() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM lost_reports").fetchone()["n"],1)

    def test_kakao_search_and_failure_keep_report_state(self):
        from app.kakao import app
        self.seed()
        state = {**new_state(), "stage": "submitted", "report_id": "L-000001", "fields": {**FIELDS, "photo": uuid4().hex}}
        self.save_report_photo(state, "test-bot", "u")
        with intake_store.connect() as conn:
            conn.execute("INSERT INTO kakao_intake_sessions (bot_id,user_id,state) VALUES ('test-bot','u',%s)",(Jsonb(state),))
        payload = {"bot":{"id":"test-bot"},"userRequest":{"user":{"id":"u"},"utterance":"습득물 검색"}}
        with TestClient(app) as client:
            client.post("/kakao/skill",json=payload,headers={"X-Skill-Key":"test-secret"})
            self.assertIn("F-0002",intake_store.latest_reply("test-bot","u")["last_reply"]["text"])
            self.assertNotIn("photo", self.search_api.call_args.kwargs)
            with patch("app.intake_search.search",side_effect=RuntimeError):
                client.post("/kakao/skill",json=payload,headers={"X-Skill-Key":"test-secret"})
            self.assertIn("접수는 저장",intake_store.latest_reply("test-bot","u")["last_reply"]["text"])

    def test_restart_recovery_is_persisted_and_does_not_touch_other_workers(self):
        from app import jobs
        with patch.object(jobs,"DB_URL",self.target), patch.object(jobs,"JOBS",{}):
            jobs.load()
            jobs.update("local",status="running",worker_owner=jobs.WORKER_ID)
            jobs.update("other",status="running",worker_owner="other-worker")
            jobs.update("approval",status="waiting_approval",worker_owner=jobs.WORKER_ID)
            loaded=jobs.load()
            self.assertEqual(loaded["local"]["status"],"failed")
            self.assertEqual(loaded["other"]["status"],"running")
            self.assertEqual(loaded["approval"]["status"],"waiting_approval")
            with intake_store.connect() as conn:
                self.assertEqual(conn.execute("SELECT data->>'status' AS status FROM jobs WHERE thread_id='local'").fetchone()["status"],"failed")

    def test_telegram_place_and_pages_persist_without_new_report_or_search(self):
        from test_telegram import update
        from test_intake_improvements import results
        state = {**new_state(), "stage": "submitted", "report_id": "L-000001",
                 "fields": {**FIELDS, "place": "확인 불가"}}
        with intake_store.connect() as conn:
            conn.execute("INSERT INTO telegram_intake_sessions VALUES ('telegram:test','42',%s,%s)",
                         (Jsonb(state), Jsonb({"text": "접수 완료"})))
            conn.execute("INSERT INTO lost_reports (draft_id,bot_id,user_id,fields) VALUES (%s,'telegram:test','42',%s)",
                         (state["draft_id"], Jsonb(state["fields"])))
        self.search_api.return_value = results()
        api = Mock()
        telegram.process_update(api, "telegram:test", update(1, "습득물 검색"))
        self.search_api.assert_not_called()
        telegram.process_update(api, "telegram:test", update(2, "강남역"))
        first = telegram_store.session("telegram:test", "42")["state"]
        page = "page:" + first["search"]["id"] + ":1"
        telegram.process_update(api, "telegram:test", update(3, data=page))
        self.assertIn("F-005", api.send.call_args.args[1]["text"])
        telegram.process_update(api, "telegram:test", update(4, data=page))
        saved = telegram_store.session("telegram:test", "42")["state"]
        self.assertEqual(saved["search"]["page"], 1)
        self.search_api.assert_called_once()
        self.assertEqual(saved["fields"], state["fields"])
        with intake_store.connect() as conn:
            row = conn.execute("SELECT fields FROM lost_reports").fetchone()
            self.assertEqual(row["fields"], state["fields"])
        telegram.process_update(api, "telegram:test", update(5, "/new"))
        self.assertIsNone(telegram_store.session("telegram:test", "42")["state"]["search"])

    def test_kakao_place_and_page_client_extra_are_persisted(self):
        from app.kakao import app
        from test_intake_improvements import results
        state = {**new_state(), "stage": "submitted", "report_id": "L-000001",
                 "fields": {**FIELDS, "place": "확인 불가"}}
        with intake_store.connect() as conn:
            conn.execute("INSERT INTO kakao_intake_sessions (bot_id,user_id,state) VALUES ('test-bot','u',%s)",
                         (Jsonb(state),))
        self.search_api.return_value = results()
        def send(client, message, extra=None):
            response = client.post("/kakao/skill", headers={"X-Skill-Key": "test-secret"}, json={
                "bot": {"id": "test-bot"}, "userRequest": {"user": {"id": "u"}, "utterance": message},
                "action": {"clientExtra": extra or {}}})
            self.assertEqual(response.status_code, 200)
            return intake_store.latest_reply("test-bot", "u")["last_reply"]
        with TestClient(app) as client:
            self.assertIn("장소가 필요", send(client, "습득물 검색")["text"])
            self.search_api.assert_not_called()
            first = send(client, "강남역")
            extra = first["buttons"][0]["extra"]
            second = send(client, "다음 결과", extra)
            self.assertIn("F-005", second["text"])
            self.assertEqual(second, send(client, "다음 결과", extra))
            self.search_api.assert_called_once()
            stale = send(client, "다음 결과", {"search_id": "a" * 32, "page": 2})
            self.assertIn("이전 검색", stale["text"])
