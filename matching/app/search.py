"""공개 공고를 SQL로 선택하고, 사진 검색에 한해 공개 특징 벡터로 정렬한다."""
import logging
import math

from agents import search_input
from app import embeddings, storage

logger = logging.getLogger(__name__)


def cosine(left, right):
    if len(left) != len(right):
        return None
    left_norm, right_norm = math.hypot(*left), math.hypot(*right)
    if not left_norm or not right_norm:
        return None
    score = math.fsum((a / left_norm) * (b / right_norm) for a, b in zip(left, right))
    return max(-1.0, min(1.0, score))


def photo_search_conditions(photo, item_name):
    for hints in ({}, {"item_name": item_name}):
        try:
            observation = search_input.observe_photo(photo, **hints).strip()
        except Exception as exc:
            logger.warning("분실물 사진 판독 실패 (%s)", type(exc).__name__)
            return None
        if observation.rstrip(". ") in {"", "판독 불가"}:
            continue
        conditions = search_input.structure_photo(observation)
        if conditions is not None and conditions[0] is not None:
            return conditions
    return None


def search(item_name, lost_date, place, photo=None, *, color):
    photo_conditions = photo_search_conditions(photo, item_name) if photo is not None else None
    if photo_conditions is None:
        category, sub_category = search_input.classify_name(item_name)
        features = {}
        mode = "text" if photo is None else "photo_fallback"
    else:
        category, sub_category, photo_color, features = photo_conditions
        color = photo_color or color
        mode = "photo_filter"

    candidates = storage.find_candidates(lost_date, place, category, sub_category, color)
    text = embeddings.feature_text(features)
    if not candidates or not text:
        return {"mode": mode, "notices": candidates}

    query = embeddings.embed(text)
    vectors = storage.candidate_vectors([row["notice_id"] for row in candidates])
    for row in candidates:
        vector = vectors.get(row["notice_id"])
        row["similarity"] = cosine(query, vector) if vector is not None else None
    candidates.sort(key=lambda row: (row["similarity"] is None, -(row["similarity"] or 0)))
    return {"mode": "photo_vector", "notices": candidates[:5]}
