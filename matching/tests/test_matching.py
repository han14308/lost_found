"""임시 SQLite에서 검색 API와 승인 흐름을 검증한다. 모델과 MCP 전송만 모의한다."""
import json
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from langsmith import tracing_context

from agents import nodes, search_input
from agents.categories import notice_text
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
    def test_current_card_categories_stay_distinct(self):
        self.seed({
            "credit": notice(category="카드", sub_category="신용(체크)카드"),
            "transit": notice(category="카드", sub_category="교통카드"),
            "other": notice(category="카드", sub_category="기타카드"),
        })
        candidates = storage.find_candidates("카드", "교통카드", BLACK)
        self.assertEqual([r[0]["notice_id"] for r in candidates], ["transit"])
        self.assertEqual(candidates[0][0]["sub_category"], "교통카드")
        self.assertEqual(storage.classification("카드", "교통카드"), ("카드", "교통카드"))
        self.assertEqual(storage.classification("전자기기", "노트북"), ("전자기기", "노트북"))
        self.assertEqual(storage.classification("현금·유가증권", "통장"), ("현금·유가증권", "통장"))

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

    def test_search_proxies_to_root_and_preserves_response_order(self):
        notices = [{"notice_id": "B"}, {"notice_id": "A"}]
        with patch("app.routes.search.httpx.request") as request:
            request.return_value.status_code = 200
            request.return_value.json.return_value = {"mode": "text", "notices": notices}
            response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["notices"], notices)
        self.assertEqual(request.call_args.args[0], "POST")
        self.assertTrue(request.call_args.args[1].endswith("/api/search"))
        self.assertEqual(request.call_args.kwargs["data"]["special_notes"], NOTES)
        self.assertFalse(request.call_args.kwargs["follow_redirects"])
        self.classify.assert_not_called()
        self.embed.assert_not_called()

    def test_proxy_validation_and_static_fields(self):
        with patch("app.routes.search.httpx.request") as request:
            response = self.post(place=" ", item_name="private-marker")
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("private-marker", response.text)
            request.assert_not_called()
        page = self.client.get("/lost.html")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('type="file"', page.text)
        self.assertIn('name="special_notes"', page.text)
        self.assertIn('name="lost_date"', page.text)
        self.assertIn('name="place"', page.text)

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
            graph.update_state(config, state, as_node="public_writer")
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
        published_rows = storage.list_public_notices()
        self.assertEqual([row["notice_id"] for row in published_rows], [notice_id])
        self.assertNotIn("본인확인 문구", str(published_rows))


if __name__ == "__main__":
    unittest.main()
