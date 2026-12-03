"""사진이 검증된 공공데이터 습득물을 보관하는 독립 SQLite 저장소."""

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath


DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "lost_found.sqlite3"
IDENTITY_FIELDS = ("source", "atc_id", "fd_sn")
TEXT_FIELDS = (
    *IDENTITY_FIELDS, "item_name", "category", "sub_category", "found_date",
    "found_place", "storage_place", "organization", "contact", "color",
    "description", "image_url", "image_path", "image_sha256", "fetched_at",
)
REQUIRED_FIELDS = (*IDENTITY_FIELDS, "item_name", "image_url", "image_path")
STORED_FIELDS = (*TEXT_FIELDS, "image_width", "image_height", "raw_json")

# Drafts with an unresolved category remain visible as 미분류; source labels do
# not silently fill in a value the photo reviewer could not determine.
ANNOTATED_CATEGORY_SQL = (
    "CASE WHEN a.annotation_json IS NULL THEN f.category "
    "WHEN json_type(a.annotation_json, '$.category') IS NOT NULL "
    "THEN coalesce(json_extract(a.annotation_json, '$.category'), '미분류') "
    "ELSE coalesce(json_extract(a.annotation_json, '$.major_category'), f.category) END"
)


class FoundItemStore:
    """각 작업마다 연결을 열어 웹 서버와 수집 명령에서 함께 사용할 수 있다.

    ``upsert``는 검증한 사진 메타데이터를 포함한 전체 레코드를 받는다.
    동일 (source, atc_id, fd_sn)를 다시 저장해도 공개용 정수 id는 유지된다.
    """

    def __init__(self, db_path=DEFAULT_DB_PATH):
        self.db_path = Path(db_path)

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(str(self.db_path), timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS found_items (
                    id INTEGER PRIMARY KEY,
                    source TEXT NOT NULL CHECK (length(trim(source)) > 0),
                    atc_id TEXT NOT NULL CHECK (length(trim(atc_id)) > 0),
                    fd_sn TEXT NOT NULL CHECK (length(trim(fd_sn)) > 0),
                    item_name TEXT NOT NULL CHECK (length(trim(item_name)) > 0),
                    category TEXT NOT NULL DEFAULT '',
                    sub_category TEXT NOT NULL DEFAULT '',
                    found_date TEXT NOT NULL DEFAULT '',
                    found_place TEXT NOT NULL DEFAULT '',
                    storage_place TEXT NOT NULL DEFAULT '',
                    organization TEXT NOT NULL DEFAULT '',
                    contact TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    image_url TEXT NOT NULL CHECK (length(trim(image_url)) > 0),
                    image_path TEXT NOT NULL CHECK (length(trim(image_path)) > 0),
                    image_sha256 TEXT NOT NULL CHECK (length(image_sha256) = 64),
                    fetched_at TEXT NOT NULL,
                    image_width INTEGER NOT NULL CHECK (image_width > 0),
                    image_height INTEGER NOT NULL CHECK (image_height > 0),
                    raw_json TEXT NOT NULL,
                    UNIQUE (source, atc_id, fd_sn)
                );
                CREATE INDEX IF NOT EXISTS found_items_date_idx
                    ON found_items(found_date DESC, id DESC);
            """)
        return self

    def count(self):
        with self._connection() as connection:
            return connection.execute("SELECT count(*) FROM found_items").fetchone()[0]

    def existing_identities(self):
        with self._connection() as connection:
            rows = connection.execute("SELECT source, atc_id, fd_sn FROM found_items")
            return {tuple(row) for row in rows}

    @staticmethod
    def _prepare(item):
        record = {
            field: "" if item.get(field) is None else str(item[field]).strip()
            for field in TEXT_FIELDS
        }
        for field in REQUIRED_FIELDS:
            if not record[field]:
                raise ValueError(f"{field} must not be empty")

        relative_path = PurePosixPath(record["image_path"].replace("\\", "/"))
        windows_path = PureWindowsPath(record["image_path"])
        if (relative_path.is_absolute() or windows_path.drive or windows_path.root
                or ".." in relative_path.parts or str(relative_path) == "."):
            raise ValueError("image_path must be a relative path inside the data directory")
        record["image_path"] = relative_path.as_posix()

        if not re.fullmatch(r"[0-9a-fA-F]{64}", record["image_sha256"]):
            raise ValueError("image_sha256 must be a SHA-256 hex digest")
        record["image_sha256"] = record["image_sha256"].lower()
        for field in ("image_width", "image_height"):
            value = item.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{field} must be a positive integer")
            record[field] = value

        raw = item.get("raw_json", {})
        if isinstance(raw, str):
            raw = json.loads(raw)
        record["raw_json"] = json.dumps(raw, ensure_ascii=False, allow_nan=False)
        if not record["fetched_at"]:
            record["fetched_at"] = datetime.now(timezone.utc).isoformat()
        return record

    def upsert(self, item):
        record = self._prepare(item)
        columns = ", ".join(STORED_FIELDS)
        placeholders = ", ".join(f":{field}" for field in STORED_FIELDS)
        updates = ", ".join(
            f"{field} = excluded.{field}"
            for field in STORED_FIELDS if field not in IDENTITY_FIELDS
        )
        with self._connection() as connection:
            connection.execute(
                f"INSERT INTO found_items ({columns}) VALUES ({placeholders}) "
                f"ON CONFLICT(source, atc_id, fd_sn) DO UPDATE SET {updates}",
                record,
            )
            row = connection.execute(
                "SELECT id FROM found_items "
                "WHERE source = :source AND atc_id = :atc_id AND fd_sn = :fd_sn",
                record,
            ).fetchone()
            return row["id"]

    @staticmethod
    def _decode(row):
        if row is None:
            return None
        result = dict(row)
        result["raw_json"] = json.loads(result["raw_json"])
        if "annotation_json" in result:
            payload = result.pop("annotation_json")
            result["annotation"] = json.loads(payload) if payload else None
        return result

    def get(self, item_id):
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM found_items WHERE id = ?", (item_id,)).fetchone()
            return self._decode(row)

    def list_items(self, limit=20, offset=0, q="", category="", sort="newest", annotation_status=""):
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if not isinstance(q, str) or not isinstance(category, str):
            raise ValueError("q and category must be strings")
        if annotation_status not in ("", "pending", "draft", "reviewed"):
            raise ValueError("annotation_status must be pending, draft, reviewed, or empty")
        orders = {
            "newest": "(f.found_date = '') ASC, f.found_date DESC, f.id DESC",
            "oldest": "(f.found_date = '') ASC, f.found_date ASC, f.id ASC",
            "name": "f.item_name COLLATE NOCASE ASC, f.id ASC",
        }
        if sort not in orders:
            raise ValueError("sort must be newest, oldest, or name")
        clauses, parameters = [], []
        with self._connection() as connection:
            # Explicit transaction keeps the count and page in the same read snapshot.
            connection.execute("BEGIN")
            has_annotations = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'item_annotations'"
            ).fetchone() is not None
            source = " FROM found_items f"
            status_expression = "'pending'"
            label_expression = "NULL"
            category_expression = "f.category"
            search_fields = [f"f.{field}" for field in ("item_name", "category", "sub_category", "color",
                             "found_place", "storage_place", "organization", "atc_id")]
            if has_annotations:
                source += " LEFT JOIN item_annotations a ON a.item_id = f.id"
                status_expression = "coalesce(a.status, 'pending')"
                label_expression = "a.annotation_json"
                category_expression = ANNOTATED_CATEGORY_SQL
                orders["name"] = "coalesce(json_extract(a.annotation_json, '$.item_name'), f.item_name) COLLATE NOCASE ASC, f.id ASC"
                search_fields.extend(f"json_extract(a.annotation_json, '$.{field}')" for field in
                                     ("item_name", "category", "sub_category", "color", "features",
                                      "major_category", "minor_category", "brand", "material_shape", "material", "shape",
                                      "distinctive_features", "has_personal_info"))
            if q.strip():
                escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                clauses.append("(" + " OR ".join(f"{field} LIKE ? ESCAPE '\\'" for field in search_fields) + ")")
                parameters.extend([f"%{escaped}%"] * len(search_fields))
            if category.strip():
                clauses.append(f"{category_expression} = ?")
                parameters.append(category.strip())
            if annotation_status:
                clauses.append(f"{status_expression} = ?")
                parameters.append(annotation_status)
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            total = connection.execute("SELECT count(*)" + source + where, parameters).fetchone()[0]
            rows = connection.execute(
                f"SELECT f.*, {status_expression} AS annotation_status, {label_expression} AS annotation_json" + source + where
                + f" ORDER BY {orders[sort]} LIMIT ? OFFSET ?",
                [*parameters, limit, offset],
            ).fetchall()
            return {"items": [self._decode(row) for row in rows], "total": total,
                    "limit": limit, "offset": offset}

    def stats(self):
        with self._connection() as connection:
            connection.execute("BEGIN")
            summary = connection.execute(
                "SELECT count(*) AS total, max(fetched_at) AS latest_fetched_at FROM found_items"
            ).fetchone()
            source = " FROM found_items f"
            category = "f.category"
            if connection.execute("SELECT 1 FROM sqlite_master WHERE name='item_annotations' AND type='table'").fetchone():
                source += " LEFT JOIN item_annotations a ON a.item_id=f.id"
                category = ANNOTATED_CATEGORY_SQL
            categories = connection.execute(
                f"SELECT {category} AS name, count(*) AS count" + source +
                f" WHERE {category} <> '' GROUP BY {category} ORDER BY count DESC, name ASC"
            ).fetchall()
            return {"total": summary["total"], "categories": [dict(row) for row in categories],
                    "latest_fetched_at": summary["latest_fetched_at"]}


def initialize_db(db_path=DEFAULT_DB_PATH):
    return FoundItemStore(db_path).initialize()
