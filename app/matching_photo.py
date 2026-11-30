"""접수 서버에서 matching 원본 사진 분석을 호출하는 프로세스 연결부."""
import base64
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKER = Path(__file__).with_name("matching_photo_worker.py")


def photo_conditions(photo, item_name=None):
    # 두 프로젝트의 app/agents 패키지명이 같아 matching 작업 디렉터리에서 실행한다.
    # 원본 모듈이나 sys.modules를 덮어쓰지 않는다.
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c",
         "import runpy,sys; runpy.run_path(sys.argv[1], run_name='__main__')", str(WORKER)],
        cwd=ROOT / "matching", input=json.dumps({
            "photo": base64.b64encode(photo).decode("ascii"), "item_name": item_name}),
        capture_output=True, text=True, encoding="utf-8", timeout=180,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    if result.returncode:
        # 모델 응답이나 사진 데이터가 사용자 응답/로그에 노출되지 않도록 한다.
        raise RuntimeError("matching 사진 분석 실패")
    return json.loads(result.stdout)
