"""정답셋(golden) 평가: 사진만 주고 에이전트가 고른 대분류 · 소분류 · 색상을 정답과 비교한다.

실행(프로젝트 루트에서):
    .venv/bin/python -m eval.run_eval              # 전체 79장
    .venv/bin/python -m eval.run_eval --limit 5    # 앞에서 5장만 (빠른 확인)
    .venv/bin/python -m eval.run_eval --golden /경로/merged79_golden_images_labels   # 정답셋이 다른 곳에 있을 때
    .venv/bin/python -m eval.run_eval --score data/eval/runs/<파일>.jsonl   # 저장된 결과만 다시 채점 (모델·사진 없이)

- 정답셋: 기본 data/eval/golden/ (images/, annotations.json). git 제외라 돌릴 컴퓨터에 따로 복사한다
- 결과: data/eval/runs/<시각>.jsonl (한 줄 = 사진 한 장의 정답·예측)
- 검토: 화면 http://127.0.0.1:8000/eval.html 에서 정답 수정·맞음/틀림 직접 채점 → <시각>.review.json (채점에 반영)
- 그래프의 registration → verification 구간만 돈다 (재추출 루프 포함). privacy·approval은 분류를 바꾸지 않으니 안 부름
  → 체크포인트·jobs·공고 DB에 아무것도 쓰지 않고, 게시도 하지 않는다
"""
import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image
from pillow_heif import register_heif_opener

from agents.categories import COLOR_FAMILY_OF
from agents.graph import after_verification  # 실제 그래프와 같은 재추출 분기를 씀 (DB 연결은 get_graph()에서만 열림)
from agents.nodes import registration, verification

GOLDEN = Path("data/eval/golden")
RUNS = Path("data/eval/runs")
FIELDS = ("category", "sub_category", "color")     # 비교하는 세 항목
CONVERTED = Path("data/eval/converted")            # 아이폰 HEIC를 JPG로 바꾼 사본 (정답셋 원본은 그대로 둠)
register_heif_opener()                            # Pillow가 HEIC를 열 수 있게


def photo_for(golden: Path, image_name: str) -> Path:
    """정답셋 사진 경로. HEIC는 OpenAI 이미지 입력·브라우저·OpenCV가 못 읽으므로
    등록 화면(app/routes/drafts.py)과 똑같이 JPG로 바꿔 쓴다. 한 번 바꾸면 다시 쓰기."""
    src = golden / "images" / Path(image_name).name
    if src.suffix.lower() not in {".heic", ".heif"}:
        return src
    out = CONVERTED / f"{src.stem}.jpg"
    if not out.exists():
        CONVERTED.mkdir(parents=True, exist_ok=True)
        Image.open(src).convert("RGB").save(out, "JPEG", quality=90)
    return out


def predict(gold: dict, golden: Path) -> dict:
    """사진 한 장을 에이전트에 넣고 분류 결과를 돌려준다. 담당자 선택·메모는 비워 둠 (사진만으로 판단)."""
    state = {"report": {"date": "2026-01-01", "place": "(평가)", "finder_name": "", "org": "", "tel": "",
                        "category_main": "", "category_sub": "", "memo": "", "checks": []},
             "photo_path": str(photo_for(golden, gold["image_name"])), "handoffs": []}
    start = time.time()
    try:
        while True:                                # 그래프와 같은 순서: registration → verification → (불일치면 다시)
            state = {**state, **registration(state)}
            state = {**state, **verification(state)}
            if after_verification(state) == "privacy":
                break
        item, error = state["item"], None
        if state.get("photo_desc", "").startswith("(사진"):   # 사진을 못 읽고 글자만으로 추측한 건 → 실패로 표시
            error = state["photo_desc"]
    except Exception as e:                         # 한 장이 실패해도 나머지는 계속
        item, error = {}, f"{type(e).__name__}: {e}"
    return {"image_name": gold["image_name"],
            "gold": {f: gold[f] for f in FIELDS},
            "pred": {f: item.get(f, "") for f in FIELDS},
            "tries": state.get("tries", 0), "seconds": round(time.time() - start, 1), "error": error}


def review_path(run: Path) -> Path:
    """담당자 검토(정답 수정 · 맞음/틀림 직접 채점)는 결과 파일 옆에 따로 저장: <시각>.review.json"""
    return run.with_suffix(".review.json")


def load_review(run: Path) -> dict:
    p = review_path(run)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def judge(row: dict, review: dict) -> tuple[dict, dict]:
    """한 장의 최종 판정. 반환: (고친 정답, {항목: 맞음 여부})
    정답을 고쳤으면 고친 정답으로 자동 비교하고, 담당자가 맞음/틀림을 직접 골랐으면 그게 우선."""
    r = review.get(row["image_name"], {})
    gold = {**row["gold"], **r.get("gold", {})}
    same = {f: row["pred"][f] == gold[f] for f in FIELDS}
    # 색은 같은 계열이면 정답 (경찰도 은색을 회색·실버로 섞어 씀). 옛 목록 값(골드·베이지)은 이름 그대로 비교
    same["color"] = COLOR_FAMILY_OF.get(row["pred"]["color"], row["pred"]["color"]) == COLOR_FAMILY_OF.get(gold["color"], gold["color"])
    auto = {"category": same["category"],
            "sub_category": same["category"] and same["sub_category"],   # 소분류는 대분류까지 맞아야 정답
            "color": same["color"]}
    return gold, {f: r.get("judge", {}).get(f, auto[f]) for f in FIELDS}


def summary(rows: list[dict], review: dict) -> dict:
    judged = [(r, *judge(r, review)) for r in rows]
    total = {f: sum(v[f] for _, _, v in judged) for f in FIELDS}
    by_cat = {}
    for _, gold, v in judged:
        c = by_cat.setdefault(gold["category"], {"n": 0, **{f: 0 for f in FIELDS}})
        c["n"] += 1
        for f in FIELDS:
            c[f] += v[f]
    return {"n": len(rows), "errors": sum(bool(r["error"]) for r in rows), "reviewed": len(review),
            "total": total, "by_category": dict(sorted(by_cat.items(), key=lambda kv: -kv[1]["n"]))}


def score(rows: list[dict], review: dict) -> None:
    s, n = summary(rows, review), len(rows)
    t = s["total"]
    print(f"\n총 {n}장 (실패 {s['errors']}건, 담당자 검토 {s['reviewed']}건 반영)")
    print(f"대분류 {t['category']}/{n} = {t['category'] / n:.1%}")
    print(f"소분류 {t['sub_category']}/{n} = {t['sub_category'] / n:.1%}  (대분류 + 소분류 둘 다 맞음)")
    print(f"색상   {t['color']}/{n} = {t['color'] / n:.1%}")

    print("\n[대분류별]  정답 건수 · 대분류 · 소분류 · 색상 맞은 수")
    for cat, c in s["by_category"].items():
        print(f"  {cat:8} {c['n']:3}건  대 {c['category']:3}  소 {c['sub_category']:3}  색 {c['color']:3}")

    print("\n[틀린 것]  사진: 정답 → 예측")
    for r in rows:
        gold, v = judge(r, review)
        wrong = [f for f in FIELDS if not v[f]]
        if wrong:
            print(f"  {r['image_name']:8} " + " | ".join(f"{gold[f]} → {r['pred'][f] or '(없음)'}" for f in wrong)
                  + (f"  [오류 {r['error']}]" if r["error"] else ""))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=0, help="앞에서 N장만")
    p.add_argument("--golden", default=str(GOLDEN), help="정답셋 폴더 (images/, annotations.json)")
    p.add_argument("--score", help="저장된 결과 파일만 다시 채점")
    args = p.parse_args()

    if args.score:
        run = Path(args.score)
        score([json.loads(line) for line in run.read_text(encoding="utf-8").splitlines()], load_review(run))
        return

    golden = Path(args.golden)
    golds = json.loads((golden / "annotations.json").read_text(encoding="utf-8"))
    golds = sorted(golds, key=lambda g: int(Path(g["image_name"]).stem))   # 1.jpg, 2.jpg … 순서
    if args.limit:
        golds = golds[:args.limit]
    RUNS.mkdir(parents=True, exist_ok=True)
    out = RUNS / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    with ThreadPoolExecutor(max_workers=5) as pool, out.open("w", encoding="utf-8") as f:   # 서버 대기열과 같은 동시 5건
        rows = []
        for i, row in enumerate(pool.map(lambda g: predict(g, golden), golds), 1):
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"[{i}/{len(golds)}] {row['image_name']} {row['pred']['category']} / {row['pred']['sub_category']} / {row['pred']['color']}")
            rows.append(row)
    print(f"저장: {out}")
    score(rows, {})


if __name__ == "__main__":
    main()
