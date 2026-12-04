"""Local Ollama item-name embeddings with bounded, model-versioned reuse."""
import math
import os
from collections import OrderedDict
from threading import Lock
from urllib.parse import urlsplit

import httpx

from matching.app.embeddings import EmbeddingError

CACHE_SIZE = 8192
BATCH_SIZE = 32
cache = OrderedDict()
cache_lock = Lock()


def model_settings():
    base = (os.getenv("OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
    url = urlsplit(base)
    if (url.scheme not in {"http", "https"} or url.hostname not in {"localhost", "127.0.0.1", "::1"}
            or url.username or url.password or url.path or url.query or url.fragment):
        raise EmbeddingError("Ollama must use a loopback URL")
    model = os.getenv("SEARCH_EMBEDDING_MODEL") or "bge-m3"
    return base, model if ":" in model else f"{model}:latest"


def vectors_for(names):
    base, model = model_settings()
    try:
        with httpx.Client(base_url=base, timeout=httpx.Timeout(30, connect=2), trust_env=False) as client:
            tags = client.get("/api/tags")
            tags.raise_for_status()
            digest = next(row["digest"] for row in tags.json()["models"] if row["name"] == model)
            if not isinstance(digest, str) or not digest:
                raise ValueError("Missing model digest")
            prefix = (base, model, digest)
            names = tuple(dict.fromkeys(names))
            result = {}
            with cache_lock:
                for name in names:
                    key = (*prefix, name)
                    if key in cache:
                        cache.move_to_end(key)
                        result[name] = cache[key]
            missing = [name for name in names if name not in result]
            for start in range(0, len(missing), BATCH_SIZE):
                batch = missing[start:start + BATCH_SIZE]
                response = client.post("/api/embed", json={"model": model, "input": batch})
                response.raise_for_status()
                vectors = response.json()["embeddings"]
                if len(vectors) != len(batch):
                    raise ValueError("Incomplete embedding batch")
                for name, vector in zip(batch, vectors):
                    norm = math.hypot(*vector)
                    if not math.isfinite(norm) or not norm:
                        raise ValueError("Invalid embedding vector")
                    result[name] = tuple(vector)
            if missing:
                tags = client.get("/api/tags")
                tags.raise_for_status()
                if not any(row["name"] == model and row["digest"] == digest for row in tags.json()["models"]):
                    raise ValueError("Model changed during embedding")
                with cache_lock:
                    for name in missing:
                        key = (*prefix, name)
                        cache[key] = result[name]
                        cache.move_to_end(key)
                    while len(cache) > CACHE_SIZE:
                        cache.popitem(last=False)
            return result
    except (httpx.HTTPError, ValueError, TypeError, KeyError, StopIteration, OverflowError) as exc:
        raise EmbeddingError("Local item-name vectors unavailable") from exc
