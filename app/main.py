"""웹 서버. 실행(프로젝트 루트에서): .venv/bin/uvicorn app.main:app --port 8000  →  http://127.0.0.1:8000"""
import subprocess
import sys
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.routes import batches, drafts, eval as eval_routes, notices, lost_reports, search
from app import intake_store
from mcp_server.client import MCP_URL


def wait_ready(url, proc, seconds=15):
    """서버가 응답할 때까지 0.1초마다 확인한다."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("시작한 MCP 서버가 포트를 열기 전에 종료됐습니다.")
        try:
            response = httpx.get(url, timeout=1, trust_env=False)
        except (httpx.ConnectError, httpx.TimeoutException):
            time.sleep(0.1)
            continue
        if proc.poll() is None:
            return response
    raise TimeoutError(f"{url} 서버가 켜지지 않았습니다.")


@asynccontextmanager
async def lifespan(app):
    intake_store.initialize()
    proc = subprocess.Popen([sys.executable, "-m", "mcp_server.lost_mcp"])   # MCP 서버를 같이 켜고 끈다
    try:
        wait_ready(MCP_URL, proc)
        yield
    finally:
        proc.terminate()
        proc.wait()


app = FastAPI(lifespan=lifespan)
app.include_router(drafts.router)
app.include_router(batches.router)
app.include_router(notices.router)
app.include_router(lost_reports.router)
app.include_router(search.router)
app.include_router(eval_routes.router)               # 정답셋 평가 검토 (eval.html)
app.mount("/", StaticFiles(directory="static", html=True))   # 화면: index.html, lost.html, lost_new.html, eval.html (API 뒤에 둠)
