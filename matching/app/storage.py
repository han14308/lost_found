"""작업, 승인된 공개 공고, 본인확인 정보 및 공고 임베딩을 저장한다."""
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from agents.categories import CATEGORIES, color_label
from app import embeddings

load_dotenv()

DATA = Path(__file__).resolve().parents[1] / "data"
SCHEMA = """
CREATE TABLE IF NOT EXISTS notices (
    notice_id TEXT PRIMARY KEY,
    thread_id TEXT UNIQUE REFERENCES jobs(thread_id) DEFERRABLE INITIALLY DEFERRED,
    payload TEXT NOT NULL,
    found_date TEXT,
    place TEXT NOT NULL,
    category TEXT,
    sub_category TEXT,
    color TEXT
);
CREATE INDEX IF NOT EXISTS notices_found_date ON notices(found_date, notice_id);
CREATE TABLE IF NOT EXISTS jobs (
    thread_id TEXT PRIMARY KEY,
    created REAL NOT NULL,
    status TEXT NOT NULL,
    notice_id TEXT REFERENCES notices(notice_id),
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS notice_verification (
    notice_id TEXT PRIMARY KEY REFERENCES notices(notice_id),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notice_embeddings (
    notice_id TEXT PRIMARY KEY REFERENCES notices(notice_id),
    model TEXT NOT NULL,
    vector TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS migrations (
    name TEXT PRIMARY KEY
);
CREATE VIEW IF NOT EXISTS registry_jobs AS SELECT * FROM jobs;
CREATE VIEW IF NOT EXISTS registry_notices AS SELECT * FROM notices;
"""
PUBLIC_FIELDS = ("notice_id", "item_name", "category", "sub_category", "color", "date",
                 "place", "org", "tel", "features", "content", "prepare", "photo", "owner")
SEARCH_FIELDS = ("notice_id", "item_name", "category", "sub_category", "color", "date", "place", "org", "features", "photo")


def database_url():
    return os.getenv("DATABASE_URL", "").strip()


@contextmanager
def connect(*, write=False):
    if url := database_url():
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(url, row_factory=dict_row, connect_timeout=10) as db:
            if write:
                # SQLite's BEGIN IMMEDIATE also serializes writes across the web and MCP processes.
                db.execute("SELECT pg_advisory_xact_lock(740121081)")
            yield db
        return
    db = sqlite3.connect(DATA / "registry.sqlite", timeout=120)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def execute(db, sql, params=()):
    return db.execute(sql if isinstance(db, sqlite3.Connection) else sql.replace("?", "%s"), params)


def dump(payload):
    return json.dumps(payload, ensure_ascii=False, allow_nan=False)


def classification(category, sub_category):
    main_key, sub_key = embeddings.label_key(category), embeddings.label_key(sub_category)
    major = next((c for c in CATEGORIES if embeddings.label_key(c) == main_key), None)
    minors = CATEGORIES[major] if major else {sub for subs in CATEGORIES.values() for sub in subs}
    minor = next((s for s in minors if embeddings.label_key(s) == sub_key), None)
    return major, minor


def found_date(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        return None


def public_label(value):
    text = embeddings.normalize(value)
    return "" if embeddings.PERSONAL.search(text) else text


def insert_notice(db, notice_id, thread_id, notice, verification=None):
    category, sub_category = classification(notice.get("category"), notice.get("sub_category"))
    if not isinstance(db, sqlite3.Connection):
        from psycopg.types.json import Jsonb

        db.execute("""
            INSERT INTO notices (notice_id, thread_id, category, sub_category, item_name, color,
                found_date, place, match_place, org, tel, owner, content, photo, features, prepare, verify)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (notice_id, thread_id, category or "", sub_category or "", notice["item_name"],
                  color_label(notice.get("color")) or "", date.fromisoformat(notice["date"]), notice["place"],
                  public_label(notice["place"]).casefold(), notice["org"], notice.get("tel", ""),
                  notice.get("owner", "-"), notice["content"], notice.get("photo", ""),
                  Jsonb(notice.get("features", {})), Jsonb(notice.get("prepare", [])), Jsonb(verification or {})))
        return
    db.execute("INSERT INTO notices VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
        notice_id, thread_id, dump(notice), found_date(notice.get("date")),
        public_label(notice.get("place")).casefold(), category, sub_category,
        color_label(notice.get("color")),
    ))


def make_vector(notice):
    text = embeddings.feature_text(notice.get("features", {}))
    return embeddings.embed(text) if text else None


def insert_vector(db, notice_id, vector):
    if vector is not None:
        execute(db, "INSERT INTO notice_embeddings VALUES (?, ?, ?)",
                (notice_id, embeddings.MODEL, dump(vector)))


def save_job(db, job):
    if not isinstance(db, sqlite3.Connection):
        from psycopg.types.json import Jsonb

        db.execute("""
            INSERT INTO jobs (thread_id, data) VALUES (%s, %s)
            ON CONFLICT (thread_id) DO UPDATE SET data = excluded.data
            """, (job["thread_id"], Jsonb(job)))
        return
    db.execute("""
        INSERT INTO jobs VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(thread_id) DO UPDATE SET status=excluded.status, notice_id=excluded.notice_id,
                                            payload=excluded.payload
        """, (job["thread_id"], job["created"], job["status"], job.get("notice_id"), dump(job)))


def load_legacy(name):
    path = DATA / name
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def migrate():
    """원본과 대조할 때까지 이전 데이터와 완료 표시를 한 트랜잭션에 둔다."""
    if database_url():
        from app.postgres_storage import SCHEMA as POSTGRES_SCHEMA

        with connect(write=True) as db:
            db.execute(POSTGRES_SCHEMA)
        return None

    DATA.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript(SCHEMA)
    with connect(write=True) as db:
        if db.execute("SELECT 1 FROM migrations WHERE name='json_registry'").fetchone():
            return None

        jobs = load_legacy("jobs.json")
        saved = load_legacy("notices.json")
        notices, verification = saved.get("notices", {}), saved.get("verify", {})
        links = {}
        for thread_id, job in jobs.items():
            if job["thread_id"] != thread_id:
                raise RuntimeError("작업의 thread_id가 원본 키와 다릅니다.")
            notice_id = job.get("notice_id")
            if notice_id:
                if notice_id in links or notice_id not in notices:
                    raise RuntimeError("기존 작업과 공고의 연결을 확인할 수 없습니다.")
                links[notice_id] = thread_id
        vectors = {}
        for notice_id, notice in notices.items():
            if notice["notice_id"] != notice_id:
                raise RuntimeError("공고의 notice_id가 원본 키와 다릅니다.")
            insert_notice(db, notice_id, links.get(notice_id), notice)
            vector = make_vector(notice)
            insert_vector(db, notice_id, vector)
            if vector is not None:
                vectors[notice_id] = vector
        for job in jobs.values():
            save_job(db, job)
        db.executemany("INSERT INTO notice_verification VALUES (?, ?)",
                       ((notice_id, dump(payload)) for notice_id, payload in verification.items()))

        for table, field, expected in (("jobs", "thread_id", jobs), ("notices", "notice_id", notices),
                                       ("notice_verification", "notice_id", verification)):
            actual = {row[0]: json.loads(row[1]) for row in db.execute(f"SELECT {field}, payload FROM {table}")}
            if actual != expected:
                raise RuntimeError(f"{table} 이전 데이터가 원본과 다릅니다.")
        actual_links = dict(db.execute("SELECT notice_id, thread_id FROM notices WHERE thread_id IS NOT NULL"))
        job_links = dict(db.execute("SELECT notice_id, thread_id FROM jobs WHERE notice_id IS NOT NULL"))
        actual_vectors = {row[0]: json.loads(row[1]) for row in db.execute(
            "SELECT notice_id, vector FROM notice_embeddings WHERE model = ?", (embeddings.MODEL,))}
        if actual_links != links or job_links != links or actual_vectors != vectors or db.execute(
                "PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("작업·공고 연결 또는 공고 임베딩을 검증하지 못했습니다.")
        db.execute("INSERT INTO migrations VALUES ('json_registry')")
        return {"jobs": len(jobs), "notices": len(notices), "verification": len(verification),
                "embeddings": len(vectors), "links": len(links)}


def publish_notice(notice, verification, thread_id):
    with connect() as db:
        existing = execute(db, "SELECT notice_id FROM registry_notices WHERE thread_id = ?", (thread_id,)).fetchone()
        if existing:
            return existing["notice_id"]
        row = execute(db, "SELECT payload FROM registry_jobs WHERE thread_id = ? AND status = 'running'", (thread_id,)).fetchone()
        history = json.loads(row["payload"]).get("history", []) if row else []
        if not history or history[-1]["action"] not in {"승인", "수정후승인"}:
            raise ValueError("담당자 승인을 받은 작업만 게시할 수 있습니다.")

    vector = make_vector(notice)
    with connect(write=True) as db:
        existing = execute(db, "SELECT notice_id FROM registry_notices WHERE thread_id = ?", (thread_id,)).fetchone()
        if existing:
            return existing["notice_id"]
        if not isinstance(db, sqlite3.Connection):
            db.execute("LOCK TABLE notices IN SHARE ROW EXCLUSIVE MODE")
        ids = (row["notice_id"] for row in db.execute("SELECT notice_id FROM registry_notices"))
        largest = max((int(notice_id[2:]) for notice_id in ids if re.fullmatch(r"F-[0-9]+", notice_id)), default=0)
        notice_id = f"F-{largest + 1:04d}"
        insert_notice(db, notice_id, thread_id, {**notice, "notice_id": notice_id}, verification)
        if isinstance(db, sqlite3.Connection):
            db.execute("INSERT INTO notice_verification VALUES (?, ?)", (notice_id, dump(verification)))
        insert_vector(db, notice_id, vector)
        job = json.loads(execute(db, "SELECT payload FROM registry_jobs WHERE thread_id = ?", (thread_id,)).fetchone()["payload"])
        draft = job.get("draft") or {}
        draft.update(public=notice["features"], verify=verification["features"],
                     handover=verification["handover"], notice=notice)
        job.update(notice_id=notice_id, draft=draft)
        save_job(db, job)
        return notice_id


def count_notices():
    with connect() as db:
        return db.execute("SELECT count(*) AS total FROM registry_notices").fetchone()["total"]


def get_public_notice(notice_id):
    with connect() as db:
        row = execute(db, "SELECT payload FROM registry_notices WHERE notice_id = ?", (notice_id,)).fetchone()
        if row is None:
            return None
        notice = json.loads(row["payload"])
        return {key: notice[key] for key in PUBLIC_FIELDS if key in notice}


def public_summary(row):
    notice = json.loads(row["payload"])
    result = {key: notice[key] for key in SEARCH_FIELDS if key in notice}
    for key in ("item_name", "place", "org"):
        result[key] = public_label(notice.get(key))
    result["features"] = embeddings.public_features(notice.get("features", {}))
    return result


def list_public_notices():
    with connect() as db:
        rows = db.execute("SELECT payload FROM registry_notices ORDER BY found_date DESC, notice_id DESC")
        return [public_summary(row) for row in rows]


def find_candidates(lost_date, place, category, sub_category, color=None):
    with connect() as db:
        sqlite = isinstance(db, sqlite3.Connection)
        locate = "instr" if sqlite else "strpos"
        filters = ["found_date >= ?", f"{locate}(place, ?) > 0"]
        params = [lost_date.isoformat() if sqlite else lost_date, embeddings.normalize(place).casefold()]
        for field, value in (("category", category), ("sub_category", sub_category), ("color", color)):
            if value is not None:
                filters.append(f"({field} IS NULL OR {field} = ?)")
                params.append(value)
        sql = f"SELECT payload FROM registry_notices WHERE {' AND '.join(filters)} ORDER BY found_date, notice_id"
        return [public_summary(row) for row in execute(db, sql, params)]


def candidate_vectors(notice_ids):
    with connect() as db:
        if isinstance(db, sqlite3.Connection):
            rows = db.execute("""
                SELECT notice_id, vector FROM notice_embeddings
                WHERE model = ? AND notice_id IN (SELECT value FROM json_each(?))
                """, (embeddings.MODEL, dump(notice_ids)))
        else:
            rows = db.execute("""
                SELECT notice_id, vector FROM notice_embeddings WHERE model = %s AND notice_id = ANY(%s)
                """, (embeddings.MODEL, list(notice_ids)))
        return {row["notice_id"]: json.loads(row["vector"]) for row in rows}


if __name__ == "__main__":
    result = migrate()
    print(result if result is not None else "저장소 준비가 완료되었습니다.")
