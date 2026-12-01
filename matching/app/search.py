"""공개 공고를 SQL로 선택하고 특이사항의 코사인 유사도로 정렬한다."""
import logging
import math

from agents import search_input
from app import embeddings, storage

logger = logging.getLogger(__name__)


class ClassificationUnavailable(Exception):
    """물품명으로 유효한 분류 조합을 결정하지 못했다."""


def cosine(left, right):
    if len(left) != len(right):
        return None
    left_norm, right_norm = math.hypot(*left), math.hypot(*right)
    if not left_norm or not right_norm:
        return None
    score = math.fsum((a / left_norm) * (b / right_norm) for a, b in zip(left, right))
    return max(-1.0, min(1.0, score))


def search(item_name, *, color, special_notes):
    category, sub_category = search_input.classify_name(item_name)
    if category is None or sub_category is None:
        raise ClassificationUnavailable

    candidates = storage.find_candidates(category, sub_category, color)
    if not candidates:
        return {"notices": []}

    embedding_failed = False

    def embed_notes(text):
        nonlocal embedding_failed
        if not text:
            return None
        try:
            return embeddings.embed(text)
        except embeddings.EmbeddingError:
            embedding_failed = True
            return None

    query = embed_notes(embeddings.search_notes(special_notes))
    for notice, notes in candidates:
        vector = embed_notes(notes) if query is not None else None
        notice["similarity"] = cosine(query, vector) if vector is not None else None

    notices = [notice for notice, _ in candidates]
    notices.sort(key=lambda notice: (notice["similarity"] is None, -(notice["similarity"] or 0)))
    if embedding_failed:
        logger.warning("검색 특이사항 임베딩 실패")
        return {"notices": notices, "embedding_failed": True}
    return {"notices": notices}
