"""C6 keyword scoring, name-100 and reciprocal rank fusion."""
import math
import re
from collections import Counter

from matching.app.embeddings import normalize

WORDS = re.compile(r"[^\W_]+", re.UNICODE)


def cosine(left, right):
    if not left or not right or len(left) != len(right):
        return None
    left_norm, right_norm = math.hypot(*left), math.hypot(*right)
    if not left_norm or not right_norm:
        return None
    score = math.fsum((a / left_norm) * (b / right_norm) for a, b in zip(left, right))
    return max(-1.0, min(1.0, score))


def terms(value):
    words = WORDS.findall(normalize(value).casefold())
    compact = "".join(words)
    return [*(f"w:{word}" for word in words),
            *(f"c{n}:{compact[i:i+n]}" for n in (2, 3) for i in range(len(compact) - n + 1))]


def keyword_order(names, query):
    documents = {key: Counter(terms(name) * 2) for key, name in names.items()}
    lengths = {key: sum(doc.values()) for key, doc in documents.items()}
    frequency = Counter()
    for document in documents.values():
        frequency.update(document.keys())
    count = len(documents)
    average = sum(lengths.values()) / max(count, 1) or 1
    idf = {term: math.log1p((count - freq + .5) / (freq + .5)) for term, freq in frequency.items()}
    exact = "".join(WORDS.findall(normalize(query).casefold()))
    query_terms = set(terms(query))
    scores = {}
    for key, document in documents.items():
        matches = sorted(query_terms & document.keys())
        if not matches:
            continue
        scale = 1.2 * (.25 + .75 * lengths[key] / average)
        score = math.fsum(idf[term] * document[term] * 2.2 / (document[term] + scale) for term in matches)
        scores[key] = score + (2 if exact == "".join(WORDS.findall(names[key].casefold())) else 0)
    return sorted(scores, key=lambda key: -scores[key])


def name100_order(keys, notices, similarities, pair, color):
    def score(key):
        notice = notices[key]
        cosine_score = similarities.get(key)
        if cosine_score is None:
            return None
        sub_match = bool(pair[1] and pair == (notice["category"], notice["sub_category"]))
        color_match = bool(pair[0] and color and color == notice["color"])
        return .85 * ((cosine_score + 1) / 2) + (1 - .85) / 2 * (sub_match + color_match)

    scores = {key: score(key) for key in keys}
    return sorted(keys, key=lambda key: (scores[key] is None, -(scores[key] or 0), key))


def fuse(channels, k, budget):
    evidence = {}
    for source, keys in channels.items():
        for rank, key in enumerate(keys[:budget], 1):
            evidence.setdefault(key, {})[source] = rank
    scores = {key: math.fsum(1 / (k + rank) for rank in sources.values())
              for key, sources in evidence.items()}
    order = sorted(scores, key=lambda key: (-scores[key], key))[:budget]
    return order, {key: evidence[key] for key in order}
