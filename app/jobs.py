"""초안 작업 대기열. LLM 처리는 뒤에서 돌리고, 화면은 thread_id로 상태만 조회한다.

- 동시에 MAX_RUNNING건 처리, 넘치는 건 POOL이 알아서 순서 대기
- 대기 중인 건이 MAX_WAITING을 넘을 때만 새 요청을 막는다
- 승인 대기는 interrupt로 멈춘 State가 checkpointer(Postgres)에 저장될 뿐이라 일꾼을 차지하지 않는다
- 작업 기록은 Postgres(Supabase) jobs 테이블에 계속 쌓인다 (등록 입력, 사진 판독, 초안, 담당자 결정 이력 → 개선용 데이터셋)
  작업 하나 = 한 줄. 내용은 예전 jobs.json과 같은 dict를 jsonb 칸에 그대로 담는다
"""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg.types.json import Jsonb

from agents.graph import graph                   # (agents.nodes가 .env를 읽어 둠 → DATABASE_URL 사용 가능)

MAX_RUNNING = 5                                   # 동시에 돌리는 초안 작업 수 (초안 값, 평가 후 조정)
MAX_WAITING = 100                                  # 대기열 상한. 넘으면 "잠시 후 다시"
POOL = ThreadPoolExecutor(max_workers=MAX_RUNNING)
DB_URL = os.environ["DATABASE_URL"]              # Supabase Session pooler 주소 (.env, git 제외)
LOCK = threading.Lock()                           # 여러 스레드가 같은 작업을 동시에 고치지 않게


def load() -> dict[str, dict]:
    with psycopg.connect(DB_URL) as conn:         # with 블록이 끝나면 저장(commit)하고 연결을 닫음
        conn.execute("create table if not exists jobs (thread_id text primary key, data jsonb not null)")
        conn.execute("alter table jobs enable row level security")   # Supabase 공개 API(anon)로는 못 읽게. 우리 접속(소유자)은 그대로
        rows = conn.execute("select data from jobs").fetchall()
    jobs = {data["thread_id"]: data for (data,) in rows}
    for job in jobs.values():                     # 처리 도중 서버가 꺼진 건은 실패로 표시 (승인 대기 건은 그대로 이어 감)
        if job["status"] in ("queued", "running"):
            job.update(status="failed", error="서버 재시작으로 처리가 중단됐습니다. 다시 등록해 주세요.")
    return jobs


JOBS: dict[str, dict] = load()                    # thread_id → 상태


def update(thread_id: str, **fields) -> dict:
    """작업 상태를 바꾸고 바로 DB에 쓴다. 바꾸기와 쓰기를 한 잠금 안에서 해 스레드끼리 꼬이지 않게."""
    with LOCK:
        job = JOBS.setdefault(thread_id, {"thread_id": thread_id, "created": time.time(), "history": []})
        job.update(fields)
        with psycopg.connect(DB_URL) as conn:     # 바뀐 작업 한 줄만 저장 (없으면 추가, 있으면 덮어쓰기)
            conn.execute("insert into jobs (thread_id, data) values (%s, %s) "
                          "on conflict (thread_id) do update set data = excluded.data", (thread_id, Jsonb(job)))
        return job


def is_full() -> bool:
    return sum(j["status"] == "queued" for j in list(JOBS.values())) >= MAX_WAITING   # list(): 다른 스레드가 추가해도 안전


def submit(thread_id: str, graph_input, **meta):
    """작업을 대기열에 넣고 바로 돌아온다. graph_input은 처음 State 또는 Command(resume=...)."""
    update(thread_id, **meta, status="queued", error=None)
    POOL.submit(run, thread_id, graph_input)


def add_history(thread_id: str, decision: dict):
    """담당자 결정 이력. 무엇을 고쳤는지가 개선에 가장 쓸모 있는 데이터."""
    update(thread_id, history=JOBS[thread_id].get("history", []) + [{"at": time.time(), **decision}])


def run(thread_id: str, graph_input):
    update(thread_id, status="running")
    try:
        out = graph.invoke(graph_input, {"configurable": {"thread_id": thread_id}})
        hs = out.get("handoffs", [])                # 실제로 일을 넘긴 순서 (재추출은 registration_agent가 반복)
        path = [h["from_agent"] for h in hs] + [hs[-1]["to_agent"]] if hs else []
        if out.get("photo_path"):                 # 가린 사진 경로 (registration이 State에 등록) → 사진 보기 주소가 씀
            update(thread_id, photo_path=out["photo_path"])
        if "__interrupt__" in out:                # 담당자 결정을 기다리며 멈춤
            update(thread_id, **out["__interrupt__"][0].value, path=path, item=out.get("item"), status="waiting_approval")
        else:                                     # published / discarded
            update(thread_id, path=path, item=out.get("item"), status=out["status"],
                   notice_id=out.get("notice_id"), draft=out.get("draft"))
    except Exception as e:                        # 실패해도 다른 작업은 계속 돈다
        update(thread_id, status="failed", error=f"{type(e).__name__}: {e}")
