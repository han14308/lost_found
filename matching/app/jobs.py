"""초안 처리 대기열과 작업 기록."""
import json
import time
from concurrent.futures import ThreadPoolExecutor

from app import storage

MAX_RUNNING = 5
MAX_WAITING = 100
POOL = ThreadPoolExecutor(max_workers=MAX_RUNNING)
graph = None


def get(thread_id):
    with storage.connect() as db:
        row = storage.execute(db, "SELECT payload FROM registry_jobs WHERE thread_id = ?", (thread_id,)).fetchone()
        return json.loads(row["payload"]) if row else None


def list_jobs():
    with storage.connect() as db:
        return [json.loads(row["payload"]) for row in db.execute("SELECT payload FROM registry_jobs ORDER BY created DESC")]


def recover_interrupted():
    if storage.database_url():
        # Other team members may still be processing these jobs.
        return
    with storage.connect(write=True) as db:
        rows = db.execute("""SELECT j.payload, n.notice_id FROM jobs j
                             LEFT JOIN notices n ON n.thread_id = j.thread_id
                             WHERE j.status IN ('queued', 'running')""").fetchall()
        for row in rows:
            job = json.loads(row["payload"])
            if row["notice_id"]:
                job.update(status="published", notice_id=row["notice_id"], error=None)
            else:
                job.update(status="failed", error="서버 재시작으로 처리가 중단됐습니다. 다시 등록해 주세요.")
            storage.save_job(db, job)


def update(thread_id, **fields):
    with storage.connect(write=True) as db:
        row = storage.execute(db, "SELECT payload FROM registry_jobs WHERE thread_id = ?", (thread_id,)).fetchone()
        job = json.loads(row["payload"]) if row else {"thread_id": thread_id, "created": time.time(), "history": []}
        job.update(fields)
        storage.save_job(db, job)


def is_full():
    with storage.connect() as db:
        return db.execute("SELECT count(*) AS total FROM registry_jobs WHERE status = 'queued'").fetchone()["total"] >= MAX_WAITING


def submit(thread_id, graph_input, **meta):
    update(thread_id, **meta, status="queued", error=None)
    POOL.submit(run, thread_id, graph_input)


def submit_decision(thread_id, decision, graph_input):
    with storage.connect(write=True) as db:
        row = storage.execute(db, "SELECT payload FROM registry_jobs WHERE thread_id = ? AND status = 'waiting_approval'",
                         (thread_id,)).fetchone()
        if row is None:
            return False
        job = json.loads(row["payload"])
        history = job.get("history", []) + [{"at": time.time(), "draft_before": job.get("draft"), **decision}]
        job.update(history=history, status="queued", error=None)
        storage.save_job(db, job)
    POOL.submit(run, thread_id, graph_input)
    return True


def run(thread_id, graph_input):
    update(thread_id, status="running")
    try:
        out = graph.invoke(graph_input, {"configurable": {"thread_id": thread_id}})
        handoffs = out.get("handoffs", [])
        path = [h["from_agent"] for h in handoffs] + [handoffs[-1]["to_agent"]] if handoffs else []
        if "__interrupt__" in out:
            update(thread_id, **out["__interrupt__"][0].value, path=path, item=out.get("item"),
                   photo_path=out.get("masked_photo_path"), status="waiting_approval")
        else:
            update(thread_id, path=path, item=out.get("item"), status=out["status"],
                   notice_id=out.get("notice_id"), draft=out.get("draft"))
    except Exception as exc:
        update(thread_id, status="failed", error=f"{type(exc).__name__}: {exc}")
