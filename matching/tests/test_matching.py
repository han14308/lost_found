"""임시 SQLite에서 검색 API와 승인 흐름을 검증한다. 모델과 MCP 전송만 모의한다."""
import json
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, call, patch

from fastapi.testclient import TestClient
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from langsmith import tracing_context
from openai import OpenAIError

from agents import nodes, search_input
from agents.categories import COLORS, notice_text
from agents.graph import assemble
from app import embeddings, jobs, storage
from app.main import app
from mcp_server.lost_mcp import notice_info, publish_notice

LOST_DATE = date(2026, 11, 25)
BLACK, WHITE = "블랙(검정)색", "화이트(흰)색"
MAJOR, MINOR = "전자기기", "무선이어폰"
NOTES = "타원형, 왼쪽에 흠집"
VERIFY = {"features": {"특이사항": "본인확인 문구"},
          "handover": {"methods": ["확인"], "questions": [{"question": "무엇인가요?", "answer": "본인확인 문구"}]}}


def notice(notes="없음", **fields):
    body = notice_text("보관 기관", LOST_DATE.isoformat(), "무선 이어폰", BLACK, {})
    return {"item_name": "무선 이어폰", "category": MAJOR, "sub_category": MINOR, "color": BLACK,
            "date": LOST_DATE.isoformat(), "place": "강남역", "org": "보관 기관",
            "features": {}, "prepare": ["기존 확인 방법"], "content": body.removesuffix("없음") + notes, **fields}


class MatchingTests(unittest.TestCase):
    def test_merged_card_search_preserves_legacy_records(self):
        self.seed({
            "card-old": notice(category="카드", sub_category="신용(체크)카드"),
            "card-new": notice(category="카드", sub_category="카드"),
            "card-other": notice(category="카드", sub_category="기타카드"),
        })
        with storage.connect(write=True) as db:
            db.execute("UPDATE notices SET sub_category=? WHERE notice_id=?", ("신용(체크)카드", "card-old"))
        candidates=storage.find_candidates("카드", "카드", BLACK)
        self.assertEqual({r[0]['notice_id'] for r in candidates},{"card-old","card-new"})
        self.assertTrue(all(r[0]['sub_category']=="카드" for r in candidates))
        self.assertEqual(storage.classification("카드", "교통카드"),("카드","카드"))

    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"DATABASE_URL": ""}))
        self.enterContext(tracing_context(enabled=False))
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, "DATA", self.data))
        model = self.enterContext(patch.object(search_input, "name_model"))
        self.classify = model.invoke
        self.classify.return_value = search_input.Classification(category=MAJOR, sub_category=MINOR)
        self.embed = self.enterContext(patch.object(embeddings, "embed", return_value=[2.0, 0.0]))
        self.client = TestClient(app)

    def seed(self, records, *, verification=None, saved_jobs=None):
        files = {
            "notices.json": {"notices": {key: {**row, "notice_id": key} for key, row in records.items()},
                             "verify": verification or {}},
            "jobs.json": saved_jobs or {},
        }
        for filename, payload in files.items():
            (self.data / filename).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        result = storage.migrate()
        self.embed.assert_not_called()
        return result

    def post(self, **overrides):
        form = {"item_name": "에어팟", "lost_date": LOST_DATE.isoformat(), "place": "강남역",
                "color": BLACK, "special_notes": NOTES, **overrides}
        return self.client.post("/api/search", data={key: value for key, value in form.items() if value is not None})

    def test_filters_then_ranks_all_candidates_by_cosine(self):
        self.seed({
            "01-negative": notice("직사각형"),
            "02-missing": notice("  ", features={"제조사": "임베딩 제외", "특이사항": "본인확인 문구"}),
            "03-best": notice("타원형", item_name="블루투스 헤드셋", date="2025-01-01", place="역삼역",
                              features={"형태": "임베딩에 쓰지 않는 값"}),
            "04-failed": notice("금속 장식"),
            "05-zero": notice("둥근 로고"),
            "06-close": notice("가죽 소재"),
            "07-missing": notice(content="특이사항 표기가 없는 기존 공고", features={"형태": "원형"}),
            "wrong-category": notice("분류 불일치", category="휴대폰", sub_category="아이폰"),
            "wrong-sub": notice("소분류 불일치", sub_category="카메라"),
            "wrong-color": notice("색상 불일치", color=WHITE),
            "unknown-category": notice("미상 분류", category="확인 불가"),
            "unknown-sub": notice("미상 소분류", sub_category=""),
            "unknown-color": notice("미상 색상", color="확인 불가"),
        }, verification={"03-best": VERIFY})
        self.embed.side_effect = [[2, 0], [-5, 0], [8, 0], embeddings.EmbeddingError(), [0, 9], [3, 4]]
        with patch.object(storage, "find_candidates", wraps=storage.find_candidates) as query:
            order = Mock()
            order.attach_mock(query, "sql")
            order.attach_mock(self.embed, "embed")
            response = self.post(lost_date="2026-12-31", place="서울역")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(order.mock_calls, [call.sql(MAJOR, MINOR, BLACK), call.embed(NOTES),
                                           call.embed("직사각형"), call.embed("타원형"), call.embed("금속 장식"),
                                           call.embed("둥근 로고"), call.embed("가죽 소재")])
        notices = response.json()["notices"]
        self.assertEqual([(row["notice_id"], row["similarity"]) for row in notices], [
            ("03-best", 1), ("06-close", 0.6), ("05-zero", 0), ("01-negative", -1),
            ("02-missing", None), ("04-failed", None), ("07-missing", None)])
        self.assertNotIn("본인확인 문구", str(notices))
        self.assertEqual(notices[0]["features"], {"형태": "임베딩에 쓰지 않는 값"})
        self.classify.assert_called_once()
        self.assertEqual(self.classify.call_args.args[0][1].content, "에어팟")
        self.assertEqual(len(self.classify.call_args.args[0]), 2)

    def test_date_and_location_do_not_change_results_or_ties(self):
        self.seed({"B": notice("타원형", date="2024-01-01", place="역삼역"),
                   "A": notice("타원형", date="2026-11-30")})
        first = self.post().json()
        self.assertEqual(first, self.post(lost_date="2026-12-15").json())
        self.assertEqual(first, self.post(place="부산역").json())
        self.assertEqual([row["notice_id"] for row in first["notices"]], ["A", "B"])

    def test_zero_candidates_skips_embedding_without_relaxing_sql(self):
        draft = {"thread_id": "draft", "status": "review", "created": 1, "draft": {"notice": notice(NOTES)}}
        self.seed({"different": notice("흰색 로고", color=WHITE)}, saved_jobs={"draft": draft})
        with patch.object(storage, "find_candidates", wraps=storage.find_candidates) as query:
            self.assertEqual(self.post().json(), {"notices": []})
        query.assert_called_once_with(MAJOR, MINOR, BLACK)
        self.embed.assert_not_called()

    def test_invalid_classification_pairs_skip_sql(self):
        for category, sub_category in [(MAJOR, "아이폰"), (None, MINOR), (MAJOR, None)]:
            with self.subTest(category=category, sub_category=sub_category):
                self.classify.return_value = search_input.Classification(category=category, sub_category=sub_category)
                with patch.object(storage, "find_candidates") as query:
                    response = self.post()
                    self.assertEqual(response.status_code, 422)
                    self.assertIn("물품을 분류하지 못했습니다", response.json()["detail"])
                query.assert_not_called()
        self.embed.assert_not_called()

    def test_failed_query_keeps_every_candidate_unscored(self):
        self.seed({"A": notice("장식"), "B": notice()})
        self.embed.side_effect = embeddings.EmbeddingError
        data = self.post().json()
        self.assertTrue(data["embedding_failed"])
        result = data["notices"]
        self.assertEqual([(row["notice_id"], row["similarity"]) for row in result], [("A", None), ("B", None)])
        self.embed.assert_called_once_with(NOTES)

    def test_personal_information_in_notes_never_reaches_embedding(self):
        self.seed({"A": notice("연락처 010-1234-5678"), "B": notice("타원형")})
        result = self.post().json()["notices"]
        self.assertEqual([(row["notice_id"], row["similarity"]) for row in result], [("B", 1), ("A", None)])
        self.assertEqual(self.embed.call_args_list, [call(NOTES), call("타원형")])
        self.embed.reset_mock()
        result = self.post(special_notes="타원형 user@example.com").json()["notices"]
        self.assertTrue(all(row["similarity"] is None for row in result))
        self.embed.assert_not_called()

    def test_form_validation_and_static_fields(self):
        for overrides in ({"special_notes": None}, {"special_notes": ""}, {"special_notes": " \t\n"},
                          {"special_notes": "\u200b"}, {"color": None}, {"color": "임의 색상"},
                          {"place": " "}, {"lost_date": "잘못된 날짜"}):
            with self.subTest(overrides=overrides):
                self.assertEqual(self.post(**overrides).status_code, 422)
        self.classify.assert_not_called()
        self.embed.assert_not_called()
        self.assertEqual(self.client.get("/api/categories").json()["colors"], COLORS)
        page = self.client.get("/lost.html")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('type="file"', page.text)
        self.assertIn('name="special_notes" required', page.text)
        self.assertIn('name="lost_date"', page.text)
        self.assertIn('name="place"', page.text)
        self.assertNotIn("photo", app.openapi()["components"]["schemas"]["Body_find_lost_item_api_search_post"]["properties"])

    def test_validation_and_server_error_messages_hide_input(self):
        missing = self.post(special_notes=None)
        self.assertIn("필수", missing.json()["detail"])
        self.assertIn("특이사항", missing.json()["detail"])
        private_marker = "credentials-marker"
        invalid = self.post(color=private_marker)
        self.assertEqual(invalid.status_code, 422)
        self.assertIn("입력 형식", invalid.json()["detail"])
        self.assertIn("색상", invalid.json()["detail"])
        self.assertNotIn(private_marker, invalid.text)
        with patch.object(search_input, "classify_name", side_effect=OpenAIError(private_marker)):
            with self.assertLogs("app.routes.search", level="WARNING") as logs:
                unavailable = self.post()
        self.assertEqual(unavailable.status_code, 503)
        self.assertIn("물품 분류 서비스", unavailable.json()["detail"])
        self.assertNotIn(private_marker, unavailable.text + str(logs.output))
        with patch.object(storage, "find_candidates", side_effect=RuntimeError(private_marker)):
            with self.assertLogs("app.routes.search", level="ERROR") as logs:
                failed = self.post()
        self.assertEqual(failed.status_code, 500)
        self.assertIn("서버 오류", failed.json()["detail"])
        self.assertNotIn(private_marker, failed.text + str(logs.output))

    def test_migration_preserves_records_without_embedding(self):
        payload = notice("형태 타원형", private="내부 정보")
        job = {"thread_id": "thread", "created": 1, "status": "published", "notice_id": "F-0020",
               "photo_desc": "내부 판독", "history": [{"action": "승인"}]}
        self.embed.side_effect = embeddings.EmbeddingError
        stats = self.seed({"F-0020": payload}, verification={"F-0020": VERIFY}, saved_jobs={"thread": job})
        self.assertEqual(stats, {"jobs": 1, "notices": 1, "verification": 1, "links": 1})
        self.assertIsNone(storage.migrate())
        self.assertEqual(jobs.get("thread"), job)
        with storage.connect() as db:
            self.assertEqual(json.loads(db.execute("SELECT payload FROM notice_verification").fetchone()[0]), VERIFY)
            row = db.execute("SELECT thread_id, payload FROM notices WHERE notice_id='F-0020'").fetchone()
            self.assertEqual((row["thread_id"], json.loads(row["payload"])), ("thread", {**payload, "notice_id": "F-0020"}))
            self.assertEqual(list(db.execute("PRAGMA foreign_key_check")), [])
        self.assertNotIn("private", notice_info("F-0020"))
        self.embed.assert_not_called()

    def test_approval_resumes_from_checkpoint_and_keeps_verification(self):
        self.seed({})
        report = {"date": LOST_DATE.isoformat(), "place": "강남역", "org": "보관 기관", "finder_name": "비공개 이름"}
        item = {"category": MAJOR, "sub_category": MINOR, "item_name": "이어폰", "color": BLACK}
        draft = nodes.build_draft(report, item, {"형태": "원형"}, {"형태": "공개"})
        state = {"report": report, "item": item, "draft": draft, "handoffs": [], "problems": []}
        config = {"configurable": {"thread_id": "thread"}}
        decision = {"action": "수정후승인", "public": {"형태": "타원형", "특이사항": "본인확인 문구"}}
        path = self.data / "checkpoints.sqlite"
        with SqliteSaver.from_conn_string(str(path)) as checkpointer:
            graph = assemble(checkpointer)
            graph.update_state(config, state, as_node="privacy")
            self.assertIn("__interrupt__", graph.invoke(None, config))
        self.assertFalse(storage.list_public_notices())
        jobs.update("thread", status="running", draft=draft, created=time.time())
        with self.assertRaises(ValueError):
            publish_notice(draft["notice"], VERIFY, "thread")
        jobs.update("thread", history=[decision])

        def call_tool(caller, name, args):
            self.assertEqual((caller, name), ("approval", "publish_notice"))
            return {"ok": True, "data": publish_notice(**args)}

        self.embed.side_effect = embeddings.EmbeddingError
        with SqliteSaver.from_conn_string(str(path)) as checkpointer:
            with patch.object(nodes, "call_tool", side_effect=call_tool):
                published = assemble(checkpointer).invoke(Command(resume=decision), config)
        self.embed.assert_not_called()
        self.assertEqual(published["status"], "published")
        notice_id = published["notice_id"]
        self.assertEqual(jobs.get("thread")["notice_id"], notice_id)
        public = notice_info(notice_id)
        self.assertEqual(public["features"], {"형태": "타원형"})
        self.assertTrue(public["prepare"])
        self.assertNotIn("본인확인 문구", str(public))
        with storage.connect() as db:
            verification = json.loads(db.execute("SELECT payload FROM notice_verification").fetchone()[0])
        self.assertEqual(verification["features"], {"특이사항": "본인확인 문구"})
        self.assertEqual(verification["handover"]["methods"], public["prepare"])
        self.assertEqual(publish_notice(draft["notice"], VERIFY, "thread")["notice_id"], notice_id)
        self.assertEqual(storage.count_notices(), 1)
        self.embed.side_effect = None
        self.assertEqual(self.post().json()["notices"][0]["similarity"], 1)
        self.assertEqual(self.embed.call_args_list, [call(NOTES), call("형태 타원형")])


if __name__ == "__main__":
    unittest.main()
