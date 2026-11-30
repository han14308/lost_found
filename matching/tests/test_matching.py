"""회귀 테스트. 모델은 모의하고 SQLite, 등록 체크포인트, API는 실제로 사용한다."""
import io
import json
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import call, patch

from fastapi.testclient import TestClient
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from langsmith import tracing_context
from PIL import Image

from agents import nodes
from agents.graph import assemble
from app import embeddings, jobs, search, storage
from app.main import app
from mcp_server.lost_mcp import notice_info, publish_notice

LOST_DATE = date(2026, 11, 25)
BLACK = "블랙(검정)색"
WHITE = "화이트(흰)색"
CLASSIFICATION = ("전자기기", "무선이어폰")
VERIFY = {"features": {"스티커·각인": "비공개 문구"},
          "handover": {"methods": ["확인"], "questions": [{"question": "무엇인가요?", "answer": "비공개 문구"}]}}


def notice(**fields):
    return {"item_name": "무선 이어폰", "category": CLASSIFICATION[0], "sub_category": CLASSIFICATION[1],
            "color": BLACK, "date": LOST_DATE.isoformat(), "place": "서울 강남역 3번 출구", "org": "보관 기관",
            "features": {}, "prepare": ["기존 확인 방법"], **fields}


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"DATABASE_URL": ""}))
        self.enterContext(tracing_context(enabled=False))
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, "DATA", self.data))
        self.observe = self.enterContext(patch.object(search.search_input, "observe_photo", return_value="사진 특징"))
        self.structure = self.enterContext(patch.object(
            search.search_input, "structure_photo", return_value=(*CLASSIFICATION, BLACK, {"제조사": "애플"})))
        self.classify = self.enterContext(patch.object(
            search.search_input, "classify_name", return_value=CLASSIFICATION))
        self.embed = self.enterContext(patch.object(embeddings, "embed", return_value=[1.0, 0.0]))

    def seed(self, records):
        (self.data / "notices.json").write_text(json.dumps({"notices": {
            notice_id: {**payload, "notice_id": notice_id} for notice_id, payload in records.items()
        }}, ensure_ascii=False), encoding="utf-8")
        storage.migrate()
        self.embed.reset_mock()

    def find(self, photo=None, *, color=BLACK):
        return search.search("에어팟", LOST_DATE, "강남역", photo, color=color)

    def test_text_filters_by_input_color_and_returns_all_matches_in_date_order(self):
        cases = {f"F-{i:04d}": notice(date="2026-11-29", color=WHITE) for i in range(1, 7)}
        cases.update({
            "first": notice(date="2026-11-25", category="확인 불가", color="확인 불가"),
            "too-early": notice(date="2026-11-24", color=WHITE),
            "wrong-place": notice(place="역삼역", color=WHITE),
            "wrong-sub": notice(sub_category="카메라", color=WHITE),
            "wrong-color": notice(color=BLACK),
        })
        self.seed(cases)
        result = self.find(color=WHITE)
        self.assertEqual(result["mode"], "text")
        self.assertEqual([row["notice_id"] for row in result["notices"]], ["first", *list(cases)[:6]])
        self.classify.assert_called_once_with("에어팟")
        self.observe.assert_not_called()
        self.structure.assert_not_called()
        self.embed.assert_not_called()

    def test_photo_filters_before_vector_ranks_and_keeps_unscored_items(self):
        records = {
            "negative": notice(features={"제조사": "소니"}),
            "best": notice(date="2026-11-29", features={"제조사": "애플", "모델명": "AirPods"}),
            "no-features": notice(date="2026-11-26"),
            "unknown-color": notice(date="2026-11-27", color="확인 불가"),
            "unknown-sub": notice(date="2026-11-28", sub_category=""),
            "other-unscored": notice(date="2026-11-29"),
            "wrong-color": notice(color="화이트(흰)색", features={"제조사": "애플"}),
            "wrong-category": notice(category="휴대폰", sub_category="아이폰", features={"제조사": "애플"}),
        }
        self.embed.side_effect = [[-1.0, 0.0], [1.0, 0.0], [1.0, 0.0], [1.0, 0.0]]
        self.seed(records)
        self.embed.side_effect = None
        with patch.object(storage, "candidate_vectors", wraps=storage.candidate_vectors) as vectors:
            result = self.find(b"photo")
        self.assertEqual(result["mode"], "photo_vector")
        vectors.assert_called_once_with(["negative", "no-features", "unknown-color", "unknown-sub", "best", "other-unscored"])
        score = [(row["notice_id"], row["similarity"]) for row in result["notices"]]
        self.assertEqual(score, [("best", 1.0), ("negative", -1.0), ("no-features", None),
                                 ("unknown-color", None), ("unknown-sub", None)])
        self.embed.assert_called_once_with(embeddings.feature_text({"제조사": "애플"}))
        self.classify.assert_not_called()

    def test_vlm_failure_falls_back_to_name_and_input_color(self):
        self.seed({"match": notice(color=WHITE), "wrong-color": notice()})
        self.observe.side_effect = RuntimeError
        result = self.find(b"photo", color=WHITE)
        self.assertEqual(result["mode"], "photo_fallback")
        self.assertEqual([row["notice_id"] for row in result["notices"]], ["match"])
        self.observe.assert_called_once_with(b"photo")
        self.classify.assert_called_once_with("에어팟")
        self.structure.assert_not_called()
        self.embed.assert_not_called()

    def test_unreadable_photo_is_reanalyzed_once_before_text_fallback(self):
        self.seed({"match": notice(), "wrong-color": notice(color=WHITE)})
        self.structure.return_value = None
        result = self.find(b"photo")
        self.assertEqual(result["mode"], "photo_fallback")
        self.assertEqual([row["notice_id"] for row in result["notices"]], ["match"])
        self.assertEqual(self.observe.call_args_list, [call(b"photo"), call(b"photo", item_name="에어팟")])
        self.classify.assert_called_once_with("에어팟")
        self.embed.assert_not_called()

    def test_reanalyzed_photo_uses_photo_color_over_input_color(self):
        self.seed({"match": notice(), "wrong-color": notice(color=WHITE)})
        self.observe.side_effect = ["판독 불가", "사진 특징"]
        result = self.find(b"photo", color=WHITE)
        self.assertEqual(result["mode"], "photo_vector")
        self.assertEqual([row["notice_id"] for row in result["notices"]], ["match"])
        self.assertEqual(self.observe.call_args_list, [call(b"photo"), call(b"photo", item_name="에어팟")])
        self.classify.assert_not_called()

    def test_identified_photo_without_color_uses_input_color(self):
        self.seed({"match": notice(color=WHITE), "wrong-color": notice()})
        self.structure.return_value = (*CLASSIFICATION, None, {"제조사": "애플"})
        result = self.find(b"photo", color=WHITE)
        self.assertEqual(result["mode"], "photo_vector")
        self.assertEqual([row["notice_id"] for row in result["notices"]], ["match"])
        self.observe.assert_called_once_with(b"photo")
        self.classify.assert_not_called()

    def test_missing_public_features_keeps_all_sql_matches(self):
        self.seed({str(i): notice(color="검정색") for i in range(6)} | {"white": notice(color="화이트(흰)색")})
        self.structure.return_value = (*CLASSIFICATION, BLACK,
                                       {"특이사항": "비공개 문구", "모델명": "확인 불가", "브랜드": "전화번호 010-1234-5678"})
        result = self.find(b"photo")
        self.assertEqual(result["mode"], "photo_filter")
        self.assertEqual(len(result["notices"]), 6)
        self.embed.assert_not_called()

    def test_no_candidates_does_not_embed_or_retry(self):
        self.seed({"different-location": notice(place="역삼역")})
        self.assertEqual(self.find(b"photo")["notices"], [])
        self.observe.assert_called_once()
        self.structure.assert_called_once()
        self.classify.assert_not_called()
        self.embed.assert_not_called()

    def test_personal_values_do_not_enter_index_or_results(self):
        self.seed({"private-place": notice(place="강남역 010-1234-5678"),
                   "public-place": notice(item_name="명의자: 테스트", features={"제조사": "test@example.com"})})
        results = self.find()["notices"]
        self.assertEqual([row["notice_id"] for row in results], ["public-place"])
        self.assertEqual(results[0]["item_name"], "")
        self.assertEqual(results[0]["features"], {})
        self.assertNotIn("010-1234-5678", str(storage.list_public_notices()))

    def test_migration_rolls_back_on_embedding_failure_and_verifies_records(self):
        payload = {**notice(features={"제조사": "애플"}, private="내부 정보"), "notice_id": "F-0020"}
        job = {"thread_id": "thread", "created": 1, "status": "published", "notice_id": "F-0020",
               "photo_desc": "내부 판독", "history": [{"action": "승인", "draft_before": {"private": ["이름"]}}]}
        for filename, data in (("jobs.json", {"thread": job}),
                               ("notices.json", {"notices": {"F-0020": payload}, "verify": {"F-0020": VERIFY}})):
            (self.data / filename).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        self.embed.side_effect = embeddings.EmbeddingError
        with self.assertRaises(embeddings.EmbeddingError):
            storage.migrate()
        with storage.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notices").fetchone()[0], 0)
            self.assertIsNone(db.execute("SELECT 1 FROM migrations").fetchone())

        self.embed.side_effect = None
        stats = storage.migrate()
        self.assertIsNone(storage.migrate())
        self.assertEqual(stats, {"jobs": 1, "notices": 1, "verification": 1, "embeddings": 1, "links": 1})
        self.assertEqual(jobs.get("thread"), job)
        with storage.connect() as db:
            self.assertEqual(json.loads(db.execute("SELECT payload FROM notice_verification").fetchone()[0]), VERIFY)
            row = db.execute("SELECT thread_id, payload FROM notices WHERE notice_id='F-0020'").fetchone()
            self.assertEqual((row["thread_id"], json.loads(row["payload"])), ("thread", payload))
            self.assertEqual(list(db.execute("PRAGMA foreign_key_check")), [])
        self.embed.assert_called_with('{"제조사": "애플"}')
        self.assertNotIn("private", notice_info("F-0020"))
        self.assertNotIn("비공개 문구", str(storage.list_public_notices()))
        self.assertNotIn("내부 판독", str(self.find()))

    def test_approved_public_features_publish_via_checkpoint(self):
        self.seed({})
        report = {"date": LOST_DATE.isoformat(), "place": "강남역", "org": "보관 기관", "finder_name": "비공개 이름"}
        item = {"category": "전자기기", "sub_category": "무선이어폰", "item_name": "이어폰",
                "color": BLACK, "features": {"제조사": "원래 값", "모델명": "내부 판독", "내용물": "비공개 값"}}
        draft = nodes.build_draft(report, item, item["features"], {"제조사": "공개"})
        state = {"report": report, "item": item, "draft": draft, "handoffs": [], "problems": []}

        config = {"configurable": {"thread_id": "thread"}}
        decision = {"action": "수정후승인", "public": {"제조사": "최종 승인", "특이사항": "주인만 아는 특징"},
                    "verify": {"모델명": "내부 판독"}}

        def call_tool(caller, name, args):
            self.assertEqual((caller, name), ("approval", "publish_notice"))
            return {"ok": True, "data": publish_notice(**args)}

        path = self.data / "checkpoints.sqlite"
        with SqliteSaver.from_conn_string(str(path)) as checkpointer:
            first_graph = assemble(checkpointer)
            first_graph.update_state(config, state, as_node="privacy")
            first = first_graph.invoke(None, config)
            self.assertIn("__interrupt__", first)
        jobs.update("thread", status="running", draft=draft, history=[decision], created=time.time())
        with SqliteSaver.from_conn_string(str(path)) as checkpointer:
            resumed_graph = assemble(checkpointer)
            with patch.object(nodes, "call_tool", side_effect=call_tool):
                self.embed.side_effect = embeddings.EmbeddingError
                waiting = resumed_graph.invoke(Command(resume=decision), config)
                self.assertIn("__interrupt__", waiting)
                self.assertFalse(storage.list_public_notices())
                self.embed.side_effect = None
                published = resumed_graph.invoke(Command(resume={"action": "승인"}), config)
        self.assertEqual(published["status"], "published")
        self.assertEqual(jobs.get("thread")["notice_id"], published["notice_id"])
        self.assertEqual(storage.list_public_notices()[0]["features"], {"제조사": "최종 승인"})
        self.embed.assert_called_with('{"제조사": "최종 승인"}')
        with storage.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notice_embeddings").fetchone()[0], 1)
        self.assertEqual(publish_notice(draft["notice"], VERIFY, "thread")["notice_id"], published["notice_id"])
        self.assertEqual(storage.count_notices(), 1)

    def test_routes_validate_required_fields_and_accept_optional_photo(self):
        self.seed({"F-0001": notice()})
        client = TestClient(app)
        self.assertEqual(client.get("/api/notices").json()["notices"][0]["notice_id"], "F-0001")
        self.assertEqual(client.post("/api/search", data={"item_name": "에어팟"}).status_code, 422)
        data = {"item_name": "에어팟", "lost_date": LOST_DATE.isoformat(), "place": "강남역", "color": BLACK}
        self.assertEqual(client.post("/api/search", data={k: v for k, v in data.items() if k != "color"}).status_code, 422)
        self.assertEqual(client.post("/api/search", data={**data, "color": "목록에 없는 색상"}).status_code, 422)
        self.assertEqual(client.post("/api/search", data={**data, "place": " "}).status_code, 422)
        self.assertEqual(client.post("/api/search", data=data).json()["mode"], "text")
        empty_part = client.post("/api/search", data=data, files={"photo": ("blob", b"", "application/octet-stream")})
        self.assertEqual(empty_part.status_code, 200)
        self.assertEqual(empty_part.json()["mode"], "text")
        self.observe.assert_not_called()
        empty_file = client.post("/api/search", data=data, files={"photo": ("empty.jpg", b"", "image/jpeg")})
        self.assertEqual(empty_file.status_code, 422)
        self.assertIn("비어 있습니다", empty_file.json()["detail"])
        picture = io.BytesIO()
        Image.new("RGB", (32, 32), "black").save(picture, "PNG")
        result = client.post("/api/search", data=data, files={"photo": ("test.png", picture.getvalue(), "image/png")})
        self.assertEqual(result.json()["mode"], "photo_vector")
        self.assertEqual(client.post("/api/lost-reports", data=data).status_code, 405)
        self.assertFalse((self.data / "lost_reports.sqlite").exists())
        self.assertEqual(client.get("/lost.html").status_code, 200)


if __name__ == "__main__":
    unittest.main()
