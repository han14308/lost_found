"""프로젝트 루트에서 uvicorn app.main:app을 실행하는 웹 서버."""
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from agents.graph import assemble, checkpoint_lifespan
from app import jobs, storage
from app.routes import drafts, eval as eval_routes, notices, search
from mcp_server.client import MCP_HOST, MCP_PORT, MCP_URL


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
    # 다른 프로세스가 이미 쓰는 포트를 새 MCP 서버로 오인하지 않습니다.
    with socket.socket() as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind((MCP_HOST, MCP_PORT))
        except OSError as error:
            raise RuntimeError(f"MCP 포트 {MCP_PORT}에 바인딩할 수 없습니다. 다른 MCP_PORT를 설정해 주세요.") from error
    storage.migrate()
    jobs.recover_interrupted()
    with checkpoint_lifespan() as checkpointer:
        jobs.graph = assemble(checkpointer)
        proc = subprocess.Popen([sys.executable, "-m", "mcp_server.lost_mcp"])
        try:
            wait_ready(MCP_URL, proc)
            yield
        finally:
            proc.terminate()
            proc.wait()


app = FastAPI(lifespan=lifespan)
app.include_router(drafts.router)
app.include_router(notices.router)
app.include_router(search.router)
app.include_router(eval_routes.router)
app.mount("/", StaticFiles(directory="static", html=True))   # API 뒤에 정적 화면 연결
