"""실제 임시 PostgreSQL 스키마에서 이관·공고·작업 영속성을 검증한다."""
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app import intake_store, telegram_store
from app.migrate_intake import TABLES, copy_intake, snapshot


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "TEST_DATABASE_URL 설정 필요")
class DatabaseIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.url = os.environ["TEST_DATABASE_URL"]
        self.schemas = []
        self.addCleanup(self.cleanup)
        self.source = self.connection()
        self.target = self.connection()
        with self.source.transaction():
            intake_store.create_tables(self.source)
            telegram_store.create_tables(self.source)
            self.source.execute("INSERT INTO lost_reports (id,draft_id,bot_id,user_id,fields) VALUES (42,'draft','telegram:1','u',%s)",
                                (Jsonb({"item_name": "지갑", "private_features": "별 각인"}),))
            self.source.execute("INSERT INTO telegram_intake_sessions VALUES ('telegram:1','u',%s,%s)",
                                (Jsonb({"report_id": "L-000042", "confirm_token": "token"}), Jsonb({"text": "접수 완료"})))
            self.source.execute("INSERT INTO telegram_intake_updates (bot_id,update_id,reply) VALUES ('telegram:1',99,%s)",
                                (Jsonb({"text": "접수 완료"}),))
            self.source.execute("INSERT INTO telegram_polling_offsets VALUES ('telegram:1',100)")
            self.source.execute("INSERT INTO kakao_intake_sessions (bot_id,user_id,state) VALUES ('k','u',%s)",
                                (Jsonb({"fields": {"color": "검정"}}),))
            self.source.execute("INSERT INTO kakao_intake_events (event_id,bot_id,user_id,message,extra) VALUES ('e','k','u','지갑',%s)",
                                (Jsonb({}),))

    def connection(self):
        name = "test_integration_" + uuid4().hex
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        url = make_conninfo(self.url, options=f"-c search_path={name}")
        conn = psycopg.connect(url, row_factory=dict_row, autocommit=True)
        self.schemas.append((name, conn, url))
        return conn

    def cleanup(self):
        for name, conn, _ in self.schemas:
            conn.close()
            with psycopg.connect(self.url, autocommit=True) as admin:
                admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))

    def test_dry_run_makes_no_destination_tables(self):
        result = copy_intake(self.source, self.target)
        self.assertEqual(result["counts"]["lost_reports"], 1)
        self.assertIsNone(self.target.execute("SELECT to_regclass('lost_reports') AS t").fetchone()["t"])

    def test_migration_preserves_all_data_sequence_and_security(self):
        before = snapshot(self.source)
        with tempfile.TemporaryDirectory() as folder:
            backup = Path(folder) / "backup.json"
            self.assertEqual(copy_intake(self.source, self.target, apply=True, backup=backup)["status"], "copied")
            self.assertTrue(backup.is_file())
        self.assertEqual(snapshot(self.source), before)
        self.assertEqual(snapshot(self.target), before)
        self.assertEqual(copy_intake(self.source, self.target, apply=True)["status"], "unchanged")
        rls = self.target.execute("SELECT tablename,rowsecurity FROM pg_tables WHERE schemaname=current_schema()").fetchall()
        self.assertEqual({r["tablename"] for r in rls if r["rowsecurity"]}, set(TABLES))
        self.assertEqual(self.target.execute("INSERT INTO lost_reports (draft_id,bot_id,user_id,fields) "
                         "VALUES ('new','b','u','{}') RETURNING id").fetchone()["id"], 43)

    def test_conflict_rolls_back_all_changes(self):
        with self.target.transaction():
            intake_store.create_tables(self.target)
            self.target.execute("INSERT INTO lost_reports (draft_id,bot_id,user_id,fields) VALUES ('other','b','u','{}')")
        with self.assertRaisesRegex(RuntimeError, "다른 접수 데이터"):
            copy_intake(self.source, self.target, apply=True)
        self.assertEqual(self.target.execute("SELECT draft_id FROM lost_reports").fetchone()["draft_id"], "other")
        self.assertIsNone(self.target.execute("SELECT to_regclass('telegram_polling_offsets') AS t").fetchone()["t"])

    def test_publish_current_branch_draft_and_private_field_separation(self):
        from agents.nodes import build_draft
        from mcp_server import lost_mcp
        with patch.object(lost_mcp, "DB_URL", self.schemas[1][2]):
            lost_mcp.initialize()
            draft = build_draft({"date": "2026-11-30", "place": "강남역"},
                                {"category": "지갑", "item_name": "지갑"},
                                {"색상": "검정", "각인": "별"}, {"색상": "공개", "각인": "본인확인용"})
            result = lost_mcp.publish_notice(draft["notice"], draft["verify"])
            notice = lost_mcp.notice_info(result["notice_id"])
            self.assertEqual(notice["color"], "블랙(검정)색")
            self.assertEqual(notice["date"], "2026-11-30")
            self.assertNotIn("verify", notice)
            self.assertNotIn("별", str(notice))
            # 여러 승인 요청과 삭제된 번호가 있어도 기존 공고 번호를 재사용하지 않는다.
            self.target.execute("UPDATE notices SET notice_id='F-0010'")
            with ThreadPoolExecutor(max_workers=3) as pool:
                results = list(pool.map(lambda _: lost_mcp.publish_notice(draft["notice"], draft["verify"]), range(3)))
            self.assertEqual({r["notice_id"] for r in results}, {"F-0011", "F-0012", "F-0013"})

    def test_jobs_reload_and_checkpoint_resume(self):
        # 모듈 초기화도 임시 DB에서 실행한다.
        with patch.dict(os.environ, {"DATABASE_URL": self.url}):
            from app import jobs
        with patch.object(jobs, "DB_URL", self.schemas[1][2]), patch.object(jobs, "JOBS", {}):
            jobs.load()
            jobs.update("test", status="waiting_approval", title="지갑")
            self.assertEqual(jobs.load()["test"]["status"], "waiting_approval")
        from langgraph.checkpoint.postgres import PostgresSaver
        from langgraph.graph import StateGraph, START, END
        from langgraph.types import Command, interrupt
        from typing import TypedDict

        class State(TypedDict):
            result: str

        builder = StateGraph(State)
        builder.add_node("approve", lambda _: {"result": interrupt("승인?")})
        builder.add_edge(START, "approve")
        builder.add_edge("approve", END)
        config = {"configurable": {"thread_id": "integration-" + uuid4().hex}}
        with PostgresSaver.from_conn_string(self.schemas[1][2]) as saver:
            saver.setup()
            self.assertIn("__interrupt__", builder.compile(checkpointer=saver).invoke({}, config))
        with PostgresSaver.from_conn_string(self.schemas[1][2]) as saver:
            result = builder.compile(checkpointer=saver).invoke(Command(resume="승인"), config)
            self.assertEqual(result["result"], "승인")


if __name__ == "__main__":
    unittest.main()
