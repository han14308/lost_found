"""정답셋 평가 결과 검토 API: 결과 보기 → 정답 수정 · 맞음/틀림 직접 채점 (eval/run_eval.py가 만든 결과 파일)."""
import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from agents.categories import CATEGORIES, COLORS
from eval.run_eval import FIELDS, GOLDEN, RUNS, judge, load_review, photo_for, review_path, summary

router = APIRouter(prefix="/api/eval")


def run_file(name: str) -> Path:
    """목록에 있는 결과 파일만 연다 (경로 문자 차단)."""
    path = RUNS / f"{Path(name).name}.jsonl"
    if not path.exists():
        raise HTTPException(404, "없는 결과 파일입니다.")
    return path


@router.get("/runs")
def runs():
    return sorted((p.stem for p in RUNS.glob("*.jsonl")), reverse=True)   # 최신순


@router.get("/runs/{name}")
def run_detail(name: str):
    path = run_file(name)
    rows, review = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()], load_review(path)
    out = []
    for r in rows:
        gold, verdict = judge(r, review)
        out.append({**r, "gold_fixed": gold, "verdict": verdict, "review": review.get(r["image_name"], {})})
    return {"rows": out, "summary": summary(rows, review)}


@router.get("/image/{image_name}")
def image(image_name: str):
    if not (GOLDEN / "images" / Path(image_name).name).exists():
        raise HTTPException(404, "이 컴퓨터에 정답셋 사진이 없습니다. (data/eval/golden/images)")
    return FileResponse(photo_for(GOLDEN, image_name))   # HEIC는 브라우저가 못 띄우므로 JPG 사본으로


class Review(BaseModel):
    gold: dict[str, str] = {}                     # 정답이 틀렸을 때 고친 값
    judge: dict[str, bool] = {}                   # 담당자가 직접 고른 맞음(true)/틀림(false). 없으면 자동 비교
    note: str = ""


@router.put("/runs/{name}/{image_name}")
def save_review(name: str, image_name: str, rv: Review):
    path = run_file(name)
    if any(f not in FIELDS for f in [*rv.gold, *rv.judge]):
        raise HTTPException(422, f"고칠 수 있는 항목은 {FIELDS}뿐입니다.")
    if "category" in rv.gold and rv.gold["category"] not in CATEGORIES:   # 고친 정답도 categories.py 목록 값만
        raise HTTPException(422, "없는 대분류입니다.")
    if "color" in rv.gold and rv.gold["color"] not in COLORS:
        raise HTTPException(422, "없는 색상입니다.")
    review = load_review(path)
    if rv.gold or rv.judge or rv.note.strip():
        review[image_name] = rv.model_dump()
    else:
        review.pop(image_name, None)              # 다 되돌리면 검토 기록도 지움
    review_path(path).write_text(json.dumps(review, ensure_ascii=False, indent=1), encoding="utf-8")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    row = next((r for r in rows if r["image_name"] == image_name), None)
    if row is None:
        raise HTTPException(404, "결과에 없는 사진입니다.")
    gold, verdict = judge(row, review)
    return {"gold_fixed": gold, "verdict": verdict, "summary": summary(rows, review)}
