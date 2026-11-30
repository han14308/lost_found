"""검색에 사용할 승인된 공개 특징의 정제와 BGE-M3 임베딩."""
import json
import math
import os
import re
import unicodedata

import httpx
from dotenv import find_dotenv, load_dotenv

from agents.categories import ALWAYS_PRIVATE, ALWAYS_VERIFY

load_dotenv(find_dotenv())
MODEL = "bge-m3"
UNKNOWN_VALUES = {"", "확인불가", "미확인", "미상", "불명", "없음", "unknown", "null"}
PERSONAL = re.compile(
    r"(?<!\d)(?:\d[ .()/‐–-]*){7,}(?!\d)|\b[\w.+-]+@[\w.-]+\.[a-z]+|"
    r"[가-힣][*○]{1,3}[가-힣○*]?|\d[-*]+\*|"
    r"(?:성명|이름|명의자|성함|소유자|분실자)\s*[:= ]", re.I,
)
PRIVATE_CONTEXT = re.compile(
    r"전화번호|연락처|주민.?등록|카드.?번호|계좌|성명|명의자|소유자|일련.?번호|시리얼|"
    r"각인|스티커|흠집|내용물|비밀번호|잠금화면|imei|serial|@|https?://", re.I,
)
ADDRESS = re.compile(r"[가-힣0-9]+(?:로|길|동)\s+\d+")


def normalize(value):
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value)
    return " ".join("".join(c for c in value if unicodedata.category(c) != "Cf").split())


def label_key(value):
    return "".join(normalize(value).casefold().split())


PRIVATE_FIELDS = {label_key(name) for name in ALWAYS_PRIVATE | ALWAYS_VERIFY}


def public_features(features):
    clean = {}
    for name, value in features.items():
        name, value = normalize(name), normalize(value)
        if not name or label_key(name) in PRIVATE_FIELDS or label_key(value) in UNKNOWN_VALUES:
            continue
        if any(pattern.search(f"{name}: {value}") for pattern in (PERSONAL, PRIVATE_CONTEXT, ADDRESS)):
            continue
        clean[name] = value
    return clean


def feature_text(features):
    clean = public_features(features)
    return json.dumps(clean, ensure_ascii=False, sort_keys=True) if clean else ""


class EmbeddingError(RuntimeError):
    pass


def embed(text):
    base_url = (os.getenv("OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
    try:
        response = httpx.post(f"{base_url}/api/embed", json={"model": MODEL, "input": text},
                              timeout=120, trust_env=False)
        response.raise_for_status()
        vector, = response.json()["embeddings"]
        norm = math.hypot(*vector)
        if not math.isfinite(norm) or not norm:
            raise ValueError("invalid embedding")
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError) as exc:
        raise EmbeddingError("Ollama의 BGE-M3 임베딩을 생성할 수 없습니다.") from exc
    return vector
