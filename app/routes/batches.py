"""ZIP batch intake and saved administrator decisions (single server process)."""
import hashlib
import threading
import zipfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app import jobs
from app.batch_archive import MAX_ARCHIVE, read_archive
from app.routes.drafts import Decision, DECISION_LOCK, decide

router = APIRouter(prefix="/api/batches")
IMPORT_LOCK = threading.Lock()


def members(batch_id):
    return sorted((j for j in list(jobs.JOBS.values()) if j.get("batch_id") == batch_id),
                  key=lambda j: j.get("sample_index", 0))


@router.get("")
def list_batches():
    batches = {}
    for job in list(jobs.JOBS.values()):
        if job.get("batch_id"):
            batch = batches.setdefault(job["batch_id"], {
                "batch_id": job["batch_id"], "name": job.get("batch_name", "ZIP"),
                "created": job["created"], "count": 0})
            batch["count"] += 1
    return sorted(batches.values(), key=lambda b: b["created"], reverse=True)


@router.post("")
def import_batch(archive: UploadFile = File(...)):
    try:
        batch_id, rows = read_archive(archive.file.read(MAX_ARCHIVE + 1))
    except (ValueError, KeyError, TypeError, zipfile.BadZipFile, OSError) as exc:
        raise HTTPException(422, f"ZIP을 읽을 수 없습니다: {exc}") from exc
    with IMPORT_LOCK:
        pending = []
        for index, row in enumerate(rows, 1):
            thread_id = hashlib.sha256(f"batch:{batch_id}:{row['sample_id']}".encode()).hexdigest()[:32]
            if thread_id not in jobs.JOBS:
                pending.append((index, thread_id, row))
        queued = sum(j["status"] == "queued" for j in list(jobs.JOBS.values()))
        if queued + len(pending) > jobs.MAX_WAITING:
            raise HTTPException(429, "대기열이 가득 찼습니다. 잠시 후 같은 ZIP으로 다시 시도하세요.")
        folder = Path("uploads") / "batches" / batch_id
        folder.mkdir(parents=True, exist_ok=True)
        for index, thread_id, row in pending:
            path = folder / f"{index:03d}{row['suffix']}"
            path.write_bytes(row["photo"])
            report = {**row["report"], "photo_url": f"/api/drafts/{thread_id}/photo"}
            jobs.submit(thread_id, {"report": report, "photo_path": str(path), "handoffs": []},
                        batch_id=batch_id, batch_name=Path(archive.filename or "사진 ZIP").name,
                        sample_id=row["sample_id"], sample_index=index, source=row["source"],
                        title=f"사진 {row['sample_id']}", date=report["date"], place=report["place"], finder="미상")
    return {"batch_id": batch_id, "count": len(rows), "submitted": len(pending),
            "existing": len(rows) - len(pending)}


@router.get("/{batch_id}")
def get_batch(batch_id: str):
    items = members(batch_id)
    if not items:
        raise HTTPException(404, "없는 묶음입니다.")
    return {"batch_id": batch_id, "name": items[0].get("batch_name"), "items": items}


def waiting_job(batch_id, thread_id):
    job = jobs.JOBS.get(thread_id)
    if not job or job.get("batch_id") != batch_id:
        raise HTTPException(404, "이 묶음에 없는 항목입니다.")
    if job["status"] != "waiting_approval":
        raise HTTPException(409, "승인 대기 중인 항목만 처리할 수 있습니다.")
    return job


@router.put("/{batch_id}/items/{thread_id}/edit")
def save_edit(batch_id: str, thread_id: str, decision: Decision):
    if decision.action != "수정후승인":
        raise HTTPException(422, "직접 수정 내용만 저장할 수 있습니다.")
    with DECISION_LOCK:
        waiting_job(batch_id, thread_id)
        jobs.update(thread_id, review_edit=decision.model_dump())
    return {"saved": True}


@router.delete("/{batch_id}/items/{thread_id}/edit")
def reset_edit(batch_id: str, thread_id: str):
    with DECISION_LOCK:
        waiting_job(batch_id, thread_id)
        jobs.update(thread_id, review_edit=None)
    return {"saved": True}


class BulkDecision(BaseModel):
    thread_ids: list[str] = Field(min_length=1, max_length=100)
    action: Literal["승인", "폐기", "수정요청"]
    comment: str = ""


@router.post("/{batch_id}/decisions")
def decide_batch(batch_id: str, request: BulkDecision):
    if request.action == "수정요청" and not request.comment.strip():
        raise HTTPException(422, "수정 요청 코멘트를 입력하세요.")
    results = []
    with DECISION_LOCK:
        for thread_id in dict.fromkeys(request.thread_ids):
            try:
                job = waiting_job(batch_id, thread_id)
                decision = Decision(**job["review_edit"]) if request.action == "승인" and job.get("review_edit") else Decision(
                    action=request.action, comment=request.comment)
                decide(thread_id, decision)
                results.append({"thread_id": thread_id, "ok": True})
            except HTTPException as exc:
                results.append({"thread_id": thread_id, "ok": False, "error": exc.detail})
            except Exception:
                results.append({"thread_id": thread_id, "ok": False, "error": "처리 요청 실패. 현재 상태를 확인해 주세요."})
    return {"results": results}
