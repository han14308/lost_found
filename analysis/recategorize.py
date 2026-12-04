"""분류 개편 전·후 그래프 — 공고 1000건의 물품명을 같은 위치(임베딩 지도)에 찍고, 색 = 대분류, × = 소분류 '기타'.

실행(프로젝트 루트에서): .venv/bin/python -m analysis.recategorize [표본 json]
  표본 json: [{"name": 물품명, "cls": "대분류 > 소분류"}, ...] (경찰청 API 공고에서 무작위 1000건, 기본 data/analysis/sample1000.json)
결과: data/analysis/before.png (경찰 등록 분류), data/analysis/after.png (새 분류표로 다시 분류)

'후'는 사진 판독이 아니라 물품명에 클러스터링에서 정한 규칙(RULES)을 적용한 것:
옛 소분류가 '기타'이거나 없어진 성별 소분류(여성용가방 등)인 공고만 다시 분류하고, 나머지는 그대로 둔다.
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
from sklearn.manifold import TSNE
from sentence_transformers import SentenceTransformer

from agents.categories import CATEGORIES

SAMPLE = Path(sys.argv[1] if len(sys.argv) > 1 else "data/analysis/sample1000.json")
OUT = Path("data/analysis")

# 클러스터링(analysis/cluster.py)에서 덩어리로 나온 이름 → 새 분류. 위에서부터 먼저 맞는 것 (반지갑이 반지보다 먼저 등)
RULES = [
    (["반지갑"], "지갑", "반지갑"), (["장지갑"], "지갑", "장지갑"), (["동전지갑", "동전 지갑"], "지갑", "동전지갑"),
    (["카드지갑", "카드 지갑", "명함지갑", "카드케이스", "맥세이프"], "지갑", "카드지갑"),
    (["보조배터리", "보조베터리", "보조 배터리"], "전자기기", "보조배터리"), (["전자담배"], "전자기기", "전자담배"),
    (["충전기", "케이블", "충전선", "어댑터"], "전자기기", "충전기·케이블"),
    (["유선이어폰", "유선 이어폰", "줄이어폰", "헤드셋", "헤드폰"], "전자기기", "유선이어폰·헤드폰"),
    (["에어팟", "무선이어폰"], "전자기기", "무선이어폰"), (["워치"], "전자기기", "스마트워치"),
    (["차키", "자동차키", "스마트키", "차량키"], "자동차", "자동차열쇠"),
    (["우산", "양산"], "기타물품", "우산"), (["텀블러", "물병"], "기타물품", "텀블러·물병"), (["열쇠"], "기타물품", "열쇠"),
    (["인형", "장난감", "피규어"], "기타물품", "인형·장난감"), (["화장품", "립밤", "틴트", "립스틱"], "기타물품", "화장품"),
    (["선글라스", "썬글라스", "선그라스"], "기타물품", "선글라스"), (["안경"], "기타물품", "안경"),
    (["팔찌", "팔지"], "귀금속", "팔찌"), (["반지"], "귀금속", "반지"), (["목걸이"], "귀금속", "목걸이"),
    (["귀걸이"], "귀금속", "귀걸이"), (["시계"], "귀금속", "시계"),
    (["파우치"], "가방", "파우치"), (["백팩"], "가방", "백팩"), (["캐리어"], "가방", "캐리어"),
    (["크로스백", "숄더백", "힙색", "슬링백"], "가방", "크로스백·숄더백"), (["손가방", "토트", "클러치"], "가방", "손가방·토트백"),
    (["에코백", "천가방"], "가방", "에코백·천가방"),
    (["학생증"], "증명서", "학생증"), (["외국인등록증", "외국인 등록증"], "증명서", "외국인등록증"),
    (["사원증", "출입증"], "증명서", "사원증·출입증"), (["복지카드", "청소년증"], "증명서", "복지카드·청소년증"),
    (["면허증"], "증명서", "면허증"), (["주민등록증", "신분증"], "증명서", "신분증"), (["여권"], "증명서", "여권"),
    (["통장"], "현금·유가증권", "통장"), (["복권", "로또", "스피또"], "현금·유가증권", "복권"), (["상품권"], "현금·유가증권", "상품권"),
    (["스타벅스", "기프트카드", "기프트 카드"], "카드", "기프트카드"),
    (["교통카드", "티머니", "기후동행"], "카드", "교통카드"), (["신용카드", "체크카드"], "카드", "신용(체크)카드"),
    (["외화", "달러", "엔화"], "현금·유가증권", "외화"), (["현금"], "현금·유가증권", "현금"),
    (["스카프", "목도리", "머플러"], "의류", "목도리·스카프"), (["장갑"], "의류", "장갑"), (["모자", "캡"], "의류", "모자"),
    (["신발", "운동화", "슬리퍼"], "의류", "신발"),
    (["가디건", "자켓", "재킷", "점퍼", "바람막이", "후드", "셔츠", "바지", "패딩", "코트", "잠바"], "의류", "옷(상의·하의·외투)"),
    (["수첩", "다이어리", "노트"], "도서용품", "수첩·노트"), (["쇼핑백"], "쇼핑백", "쇼핑백"),
]
GENDER_FALLBACK = {"여성용가방": "기타가방", "남성용가방": "기타가방", "여성용 지갑": "기타 지갑", "남성용 지갑": "기타 지갑",
                   "여성의류": "옷(상의·하의·외투)", "남성의류": "옷(상의·하의·외투)"}   # 규칙에 안 걸린 성별 소분류


def clean(name: str) -> str:
    """'STS/기타/보조배터리(흰색)' 같은 기관 표기를 걷어 내고 물품명만"""
    name = re.sub(r"\(.*?\)|\[.*?\]", "", name)
    name = re.sub(r"^(STS|국제|국내|국제STS)/|/?기타/?", "", name)
    return re.sub(r"[/,].*$", "", name).strip() or name.strip()


def recategorize(name: str, cat: str, sub: str) -> tuple[str, str]:
    if "기타" not in sub and sub not in GENDER_FALLBACK:          # 이미 구체적인 소분류는 그대로
        return cat, sub
    for words, new_cat, new_sub in RULES:
        if any(w in name for w in words):
            return new_cat, new_sub
    return cat, GENDER_FALLBACK.get(sub, sub)


def is_etc(sub: str) -> bool:
    return "기타" in sub


rows = json.loads(SAMPLE.read_text(encoding="utf-8"))
names = [clean(r["name"]) for r in rows]
before = [tuple(r["cls"].split(" > ", 1)) for r in rows]
after = [recategorize(n, c, s) for n, (c, s) in zip(names, before)]
bad = [a for b, a in zip(before, after) if a != b and a[1] not in CATEGORIES.get(a[0], [])]   # 규칙이 바꾼 것만: 나머지는 경찰 원래 분류 그대로
assert not bad, f"새 분류표에 없는 값: {set(bad)}"                  # 규칙이 categories.py와 어긋나지 않게

# 지도: t-SNE (UMAP은 같은 이름이 한 점에 뭉쳐 그림에서는 안 보여서). 같은 이름이 겹치지 않게 아주 조금 흔듦
vec = SentenceTransformer("BAAI/bge-m3").encode(names, normalize_embeddings=True)
xy = TSNE(n_components=2, perplexity=30, metric="cosine", init="pca", random_state=42).fit_transform(vec)
xy += np.random.default_rng(42).normal(0, 0.6, xy.shape)

# 색 = 대분류. 많은 순 8개만 색(기본 팔레트 순서 고정), 나머지는 회색 '그 밖'. 두 그림에서 같은 대분류는 같은 색
PALETTE = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
top = [c for c, _ in Counter(c for c, _ in before).most_common(8)]
color = {c: PALETTE[i] for i, c in enumerate(top)}
OTHER = "#b5b4ad"
# 클러스터링으로 새로 만든 소분류 → 그 공고들의 가운데에 이름표 (전·후 같은 자리)
NEW_SUBS = {s for _, _, s in RULES} - {s for subs in [["안경", "선글라스", "반지", "목걸이", "귀걸이", "시계", "면허증", "신분증", "여권",
                                                       "상품권", "교통카드", "신용(체크)카드", "현금", "외화", "모자", "신발", "쇼핑백", "무선이어폰",
                                                       "스마트워치", "자동차열쇠"]] for s in subs}
moved = [i for i, (b, a) in enumerate(zip(before, after)) if b != a]
groups = Counter(after[i][1] for i in moved if after[i][1] in NEW_SUBS)

plt.rcParams.update({"font.family": "Malgun Gothic" if sys.platform == "win32" else "AppleGothic", "axes.unicode_minus": False,
                     "figure.facecolor": "#fcfcfb", "axes.facecolor": "#fcfcfb"})


def draw(labels: list[tuple[str, str]], title: str, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(11, 8.5))
    etc = np.array([is_etc(s) for _, s in labels])
    cats = [c if c in color else "그 밖" for c, _ in labels]
    for c in top + ["그 밖"]:
        m = np.array([x == c for x in cats])
        col = color.get(c, OTHER)
        ax.scatter(xy[m & ~etc, 0], xy[m & ~etc, 1], s=22, c=col, edgecolors="#fcfcfb", linewidths=0.6, label=c, zorder=2)
        ax.scatter(xy[m & etc, 0], xy[m & etc, 1], s=30, c="#0b0b0b", marker="x", linewidths=1.4, zorder=3)   # ×는 대분류와 상관없이 검정
    placed = []
    for sub, k in groups.most_common():             # 새 소분류 이름표 (4건 이상 모인 것만, 많은 순)
        if k < 4:
            continue
        pts = xy[[i for i in moved if after[i][1] == sub]]
        x, y = pts[np.argmin(((pts - np.median(pts, axis=0)) ** 2).sum(1))]   # 가운데에 가장 가까운 실제 점
        hit = lambda yy: any(abs(x - px) < (len(sub) + len(ps)) * 0.9 + 3 and abs(yy - py) < 2.2 for px, py, ps in placed)
        y = next((y + d for d in (0, -2.2, 2.2, -4.4) if not hit(y + d)), y)   # 앞 이름표와 겹치면 위아래로 조금 옮김
        placed.append((x, y, sub))
        ax.text(x, y + 1.5, f"{sub} ({k})", fontsize=10, color="#0b0b0b", ha="center", zorder=4,
                path_effects=[pe.withStroke(linewidth=3, foreground="#fcfcfb")])
    ax.scatter([], [], s=30, c="#0b0b0b", marker="x", label="소분류 '기타'")
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False, title="대분류 (● 구체 소분류)")
    ax.set_title(title, loc="left", fontsize=13)
    ax.set_xticks([]); ax.set_yticks([])
    for s in ax.spines.values():
        s.set_visible(False)
    fig.tight_layout(); fig.savefig(path, dpi=150); plt.close(fig)


n_before, n_after = sum(is_etc(s) for _, s in before), sum(is_etc(s) for _, s in after)
OUT.mkdir(parents=True, exist_ok=True)
draw(before, f"개편 전: 경찰 등록 분류 — 공고 {len(rows)}건 중 소분류 '기타' {n_before}건 (×)", OUT / "before.png")
draw(after, f"개편 후: 새 분류표로 다시 분류 — 소분류 '기타' {n_after}건 (×)", OUT / "after.png")
print(f"기타: {n_before} → {n_after}, 다시 분류된 공고 {len(moved)}건")
print("이름표:", dict(groups.most_common()))
print("대분류 이동:", Counter(f"{b[0]}→{a[0]}" for b, a in zip(before, after) if b[0] != a[0]).most_common(10))
