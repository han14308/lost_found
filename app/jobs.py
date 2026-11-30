"""초안 작업 대기열. LLM 처리는 뒤에서 돌리고, 화면은 thread_id로 상태만 조회한다.

- 동시에 MAX_RUNNING건 처리, 넘치는 건 POOL이 알아서 순서 대기
- 대기 중인 건이 MAX_WAITING을 넘을 때만 새 요청을 막는다
- 승인 대기는 interrupt로 멈춘 State가 checkpointer에 저장될 뿐이라 일꾼을 차지하지 않는다
"""
import os
import hashlib
import socket
from pathlib import Path
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg.types.json import Jsonb

from agents.graph import get_graph

graph = get_graph()

MAX_RUNNING = 5                                   # 동시에 돌리는 초안 작업 수 (초안 값, 평가 후 조정)
MAX_WAITING = 100                                  # 대기열 상한. 넘으면 "잠시 후 다시"
POOL = ThreadPoolExecutor(max_workers=MAX_RUNNING)
DB_URL = os.environ["DATABASE_URL"]
LOCK = threading.Lock()
WORKER_ID = os.getenv("JOB_WORKER_ID") or hashlib.sha256(
    f"{socket.gethostname()}:{Path(__file__).resolve().parents[1]}".encode()).hexdigest()[:24]


def load() -> dict[str, dict]:
    with psycopg.connect(DB_URL) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS jobs (thread_id TEXT PRIMARY KEY, data JSONB NOT NULL)")
        conn.execute("ALTER TABLE jobs ENABLE ROW LEVEL SECURITY")
        conn.execute("""UPDATE jobs SET data = data || %s
            WHERE data->>'status' IN ('queued','running') AND data->>'worker_owner' = %s""",
            (Jsonb({"status": "failed", "error": "서버 재시작으로 처리가 중단됐습니다. 다시 등록해 주세요."}), WORKER_ID))
        rows = conn.execute("SELECT data FROM jobs").fetchall()
    return {data["thread_id"]: data for (data,) in rows}


JOBS: dict[str, dict] = load()


def update(thread_id: str, **fields) -> dict:
    """develop의 jobs 구조에 저장하고, 커밋 성공 후 메모리 상태를 갱신한다."""
    with LOCK:
        job = {**JOBS.get(thread_id, {"thread_id": thread_id, "created": time.time(), "history": []}), **fields}
        with psycopg.connect(DB_URL) as conn:
            conn.execute("INSERT INTO jobs (thread_id,data) VALUES (%s,%s) "
                         "ON CONFLICT (thread_id) DO UPDATE SET data=EXCLUDED.data", (thread_id, Jsonb(job)))
        JOBS[thread_id] = job
        return job


def is_full() -> bool:
    return sum(j["status"] == "queued" for j in list(JOBS.values())) >= MAX_WAITING   # list(): 다른 스레드가 추가해도 안전


def submit(thread_id: str, graph_input, **meta):
    """작업을 대기열에 넣고 바로 돌아온다. graph_input은 처음 State 또는 Command(resume=...)."""
    update(thread_id, **meta, status="queued", error=None, worker_owner=WORKER_ID)
    POOL.submit(run, thread_id, graph_input)


def add_history(thread_id: str, decision: dict):
    update(thread_id, history=JOBS[thread_id].get("history", []) + [{"at": time.time(), **decision}])


def run(thread_id: str, graph_input):
    try:
        update(thread_id, status="running")
        out = graph.invoke(graph_input, {"configurable": {"thread_id": thread_id}})
        hs = out.get("handoffs", [])                # 실제로 일을 넘긴 순서 (재추출은 registration_agent가 반복)
        path = [h["from_agent"] for h in hs] + [hs[-1]["to_agent"]] if hs else []
        if out.get("photo_path"):
            update(thread_id, photo_path=out["photo_path"])
        if "__interrupt__" in out:                # 담당자 결정을 기다리며 멈춤
            update(thread_id, **out["__interrupt__"][0].value, path=path, item=out.get("item"), status="waiting_approval")
        else:                                     # published / discarded
            update(thread_id, path=path, item=out.get("item"), status=out["status"], notice_id=out.get("notice_id"), draft=out.get("draft"))
    except Exception as e:                        # 실패해도 다른 작업은 계속 돈다
        update(thread_id, status="failed", error=f"{type(e).__name__}: {e}")
