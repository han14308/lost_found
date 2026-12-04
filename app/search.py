"""B4 → C6 → F1 search over the current public PostgreSQL notices."""
import logging
import math
import os

import psycopg

from agents.categories import CATEGORIES, color_label
from agents.search_input import classify_name
from app import intake_store, search_retrieval, search_reranker, search_vectors
from app.search_privacy import approved_notes, safe_name
from matching.app import embeddings

logger = logging.getLogger(__name__)
NOTICE_FIELDS = ("notice_id", "item_name", "category", "sub_category", "color",
                 "found_date", "place", "org", "features", "photo")


class SearchBlocked(ValueError):
    """The required search input contains protected information."""


def load_notices(lost_date, place, category):
    # This table contains published notices. Drafts and verification records are separate.
    columns = ", ".join(NOTICE_FIELDS)
    failures = []
    with intake_store.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        category_rows = []
        if category:
            try:
                with conn.transaction():
                    category_rows = conn.execute(
                        f"SELECT {columns} FROM notices WHERE found_date >= %s AND category = %s ORDER BY notice_id",
                        (lost_date, category)).fetchall()
            except psycopg.Error as exc:
                failures.append("category")
                logger.warning("search category SQL failed (%s)", type(exc).__name__)

        try:
            with conn.transaction():
                rows = conn.execute(f"SELECT {columns} FROM notices WHERE found_date >= %s ORDER BY notice_id",
                                    (lost_date,)).fetchall()
        except psycopg.Error as exc:
            if not category_rows:
                raise
            failures.append("corpus")
            logger.warning("search corpus SQL failed (%s)", type(exc).__name__)
            rows = category_rows

    notices = {}
    for row in rows:
        name = safe_name(row["item_name"])
        if not name or place not in embeddings.normalize(row["place"]).casefold():
            continue
        notice = {key: row[key] for key in NOTICE_FIELDS if key != "found_date"}
        notice.update(item_name=name, date=row["found_date"].isoformat())
        for field in ("place", "org"):
            value = embeddings.normalize(notice[field])
            notice[field] = "" if embeddings.PERSONAL.search(value) else value
        features = notice["features"]
        public = embeddings.public_features(features) if isinstance(features, dict) else {}
        notice["features"] = {key: value for key, value in public.items() if safe_name(f"{key} {value}")}
        notices[row["notice_id"]] = notice
    category_ids = [row["notice_id"] for row in category_rows if row["notice_id"] in notices]
    return notices, category_ids, failures


def search(item_name, lost_date, place, *, color, special_notes=""):
    name = safe_name(item_name)
    location = embeddings.normalize(place)
    if not name or not safe_name(location):
        logger.info("search status=blocked")
        raise SearchBlocked

    notes = approved_notes(special_notes)
    failures = []
    pair = (None, None)
    try:
        candidate = classify_name(name, notes)
        if candidate[1] in CATEGORIES.get(candidate[0], ()):
            pair = candidate
        else:
            failures.append("classification")
    except Exception as exc:
        failures.append("classification")
        logger.warning("search classification failed (%s)", type(exc).__name__)

    notices, category_ids, db_failures = load_notices(lost_date, location.casefold(), pair[0])
    failures.extend(db_failures)
    if not notices:
        return result([], failures)

    names = {key: notice["item_name"] for key, notice in notices.items()}
    similarities = {}
    try:
        vectors = search_vectors.vectors_for([name, *names.values()])
        for key, label in names.items():
            score = search_retrieval.cosine(vectors.get(name), vectors.get(label))
            if score is not None:
                similarities[key] = score
        if len(similarities) != len(names):
            failures.append("vector")
    except embeddings.EmbeddingError as exc:
        failures.append("vector")
        logger.warning("search vector failed (%s)", type(exc).__name__)

    query_color = color_label(color)
    # Canonicalize known legacy colors for scoring while preserving the response fields.
    scoring_notices = {key: {**row, "color": color_label(row["color"])} for key, row in notices.items()}
    category = search_retrieval.name100_order(category_ids, scoring_notices, similarities, pair, query_color)
    keyword = []
    try:
        if "corpus" not in db_failures:
            keyword = search_retrieval.keyword_order(names, name)
    except Exception as exc:
        failures.append("keyword")
        logger.warning("search keyword failed (%s)", type(exc).__name__)

    k = max(1, int(os.getenv("SEARCH_RRF_K", "60")))
    budget = min(50, max(1, int(os.getenv("SEARCH_CANDIDATE_BUDGET", "50"))))
    order, evidence = search_retrieval.fuse(
        {"category": category, "vector": (sorted(similarities, key=lambda key: -similarities[key])
                                          if "corpus" not in db_failures else []),
         "keyword": keyword}, k, budget)
    logger.debug("search candidate source combinations=%s", [sorted(sources) for sources in evidence.values()])
    if not order:
        return result([], failures)

    fallback = None
    query = search_reranker.text_pair_fields(name, query_color, notes)
    pairs = [(query, search_reranker.text_pair_fields(names[key], scoring_notices[key]["color"])) for key in order]
    try:
        scores = search_reranker.score_pairs(pairs)
        if len(scores) != len(order) or not all(map(math.isfinite, scores)):
            raise ValueError("Incomplete reranker scores")
        order = [key for key, score in sorted(zip(order, scores), key=lambda row: (-row[1], row[0]))]
    except Exception as exc:
        logger.warning("search reranker failed (%s)", type(exc).__name__)
        if any(key in similarities for key in order):
            order = search_retrieval.name100_order(order, scoring_notices, similarities, pair, query_color)
            fallback = "name-100"
        else:
            fallback = "channel-rank"
    return result([notices[key] for key in order], failures, fallback)


def result(notices, failures, fallback=None):
    status = "fallback" if fallback else "partial" if failures else "ok"
    logger.info("search status=%s failed=%s fallback=%s count=%d", status, ",".join(failures), fallback, len(notices))
    return {"mode": "text", "notices": notices, "search_status": status}
