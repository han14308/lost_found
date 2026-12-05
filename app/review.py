"""Local batch review server: python -m uvicorn app.review:app --port 8010.

Use one worker. A distinct worker owner keeps startup recovery scoped to this UI.
"""
import os
import subprocess
import sys
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

os.environ.setdefault("JOB_WORKER_ID", "local-batch-review-8010")

from app.routes import batches, drafts
from mcp_server.client import MCP_URL


def mcp_ready():
    try:
        return httpx.get(MCP_URL, timeout=1, trust_env=False).status_code < 500
    except httpx.HTTPError:
        return False


@asynccontextmanager
async def lifespan(app):
    proc = None
    try:
        if not mcp_ready():
            proc = subprocess.Popen([sys.executable, "-m", "mcp_server.lost_mcp"])
            deadline = time.monotonic() + 20
            while not mcp_ready():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("MCP 서버를 시작하지 못했습니다.")
                time.sleep(.2)
        yield
    finally:
        if proc is not None:
            proc.terminate()
            proc.wait()


app = FastAPI(lifespan=lifespan)
app.include_router(drafts.router)
app.include_router(batches.router)
app.mount("/", StaticFiles(directory="static", html=True))
