"""'기타' 물품 클러스터링 — 가장 기초판 (서버와 상관없는 분석용).

실행(프로젝트 루트에서): .venv/bin/python -m analysis.cluster [물품명 파일] [최소 덩어리 크기]
결과: 터미널에 덩어리별 목록, data/analysis/cluster.png 에 점 그래프
"""
import sys
from collections import Counter
from pathlib import Path

import matplotlib.pyplot as plt
import umap
from sentence_transformers import SentenceTransformer
from sklearn.cluster import HDBSCAN

ITEMS = Path(sys.argv[1] if len(sys.argv) > 1 else "analysis/sample_items.txt")   # 한 줄에 물품명 하나 (탭이 있으면 마지막 칸)
MIN = int(sys.argv[2]) if len(sys.argv) > 2 else 10
OUT = Path("data/analysis")                       # 결과물 (data/는 git 제외)

# ① 물품명 읽기
names = [line.split("	")[-1].strip() for line in ITEMS.read_text(encoding="utf-8").splitlines() if line.strip()]
print(f"물품 {len(names)}개")

# ② 임베딩: 물품명 하나 → 숫자 1024개. 뜻이 비슷하면 숫자도 비슷하게 나온다
model = SentenceTransformer("BAAI/bge-m3")        # 이미 ~/.cache/huggingface에 받아 둔 모델
vectors = model.encode(names, normalize_embeddings=True)
print("임베딩 모양:", vectors.shape)              # (물품 수, 1024)

# ③ 차원 줄이기: 1024개 숫자 → 5개 (묶기용), 2개 (그래프용)
#    숫자가 너무 많으면 '가깝다/멀다'가 흐려져서, 묶기 전에도 조금 줄여 주는 게 보통이다
small = umap.UMAP(n_components=5, n_neighbors=8, metric="cosine", random_state=42).fit_transform(vectors)
xy = umap.UMAP(n_components=2, n_neighbors=8, metric="cosine", random_state=42).fit_transform(vectors)

# ④ 묶기: 가까이 모인 점들을 한 덩어리로. 10개 이상 모여야 덩어리로 인정, 외톨이는 -1
labels = HDBSCAN(min_cluster_size=MIN).fit_predict(small)

# ⑤ 덩어리별로 무엇이 들어 있는지 보기 (이름은 사람이 보고 붙인다)
for k in sorted(set(labels), key=lambda k: (k == -1, k)):
    members = [n for n, l in zip(names, labels) if l == k]
    title = "외톨이" if k == -1 else f"덩어리 {k}"
    top = Counter(members).most_common(15)        # 같은 이름이 많아 많이 나온 순으로 줄여 보여 줌
    print(f"\n[{title}] {len(members)}개: {', '.join(f'{n}({c})' for n, c in top)}")

# ⑥ 점 그래프: 점 하나 = 물건 하나, 색 = 덩어리
plt.rcParams["font.family"] = "Malgun Gothic" if sys.platform == "win32" else "AppleGothic"   # 한글 깨짐 방지
plt.figure(figsize=(10, 8))
grouped = labels != -1
plt.scatter(xy[grouped, 0], xy[grouped, 1], c=labels[grouped], cmap="tab20", s=60)   # 덩어리: 색으로 구분
plt.scatter(xy[~grouped, 0], xy[~grouped, 1], c="black", marker="x", s=60)          # 외톨이: 검은 ×
# for (x, y), name in zip(xy, names):
#     plt.annotate(name, (x, y), fontsize=8, alpha=0.7)
plt.title("'기타' 물품 클러스터링 (색 = 덩어리, 검은 x = 외톨이)")
OUT.mkdir(parents=True, exist_ok=True)
plt.savefig(OUT / "cluster.png", dpi=120, bbox_inches="tight")
print(f"\n그래프 저장: {OUT / 'cluster.png'}")
