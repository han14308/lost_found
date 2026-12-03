"""사진 판독 결과와 검수 이력. 원본 습득물 필드는 변경하지 않는다."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from lostfound_collector.common_contract import (
    ANNOTATION_FIELDS as COMMON_FIELDS,
    SCHEMA_VERSION,
    validate_annotation as validate_repository_annotation,
    validate_review_metadata as validate_repository_metadata,
)
from lostfound_collector.split_contract import (
    SCHEMA_VERSION as SPLIT_SCHEMA_VERSION,
    validate_annotation as validate_split_annotation,
)
from lostfound_collector.storage import DEFAULT_DB_PATH


DEFAULT_OPTIONS_PATH = Path(__file__).resolve().parents[1] / "schema" / "label_options.json"
ANNOTATION_FIELDS = frozenset(COMMON_FIELDS)
REVIEW_METADATA_FIELDS = frozenset({"appearance_condition", "image_quality", "has_personal_info"})
STATUSES = ("pending", "draft", "reviewed")
_UNSET_SCHEMA_VERSION = object()
IDENTIFYING_NUMBERS = re.compile(
    r"(?<!\d)(?:01[016789][ -]?\d{3,4}[ -]?\d{4}|\d{6}-[1-8]\d{6}|"
    r"\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{4}|\d{16})(?!\d)"
)


class AnnotationValidationError(ValueError):
    pass


class AnnotationNotFound(LookupError):
    pass


class AnnotationConflict(RuntimeError):
    def __init__(self, current_revision: int):
        self.current_revision = current_revision
        super().__init__("다른 작업에서 수정되었습니다. 최신 내용을 다시 확인하세요.")


class AnnotationNotInitialized(RuntimeError):
    pass


def load_label_options(path: Path = DEFAULT_OPTIONS_PATH) -> dict:
    """저장소 계약에서 생성한 독립 옵션 파일을 읽는다."""
    with Path(path).open(encoding="utf-8") as file:
        options = json.load(file)
    expected = {"colors", "personal_info_values", "categories"}
    if not isinstance(options, dict) or not expected.issubset(options):
        raise ValueError("라벨 선택값 파일 형식이 올바르지 않습니다.")
    _options_schema_version(options)
    return options


def _options_schema_version(options):
    version = options.get("schema_version", SCHEMA_VERSION)
    if version not in (SCHEMA_VERSION, SPLIT_SCHEMA_VERSION):
        raise ValueError("라벨 선택값의 schema_version은 4.0 또는 5.0이어야 합니다.")
    return version


def validate_annotation(annotation: dict, options: dict | None = None,
                        require_complete: bool = False) -> dict:
    """초안은 미확정 분류·색상을 허용하고 검수 완료는 저장소 계약을 충족한다."""
    options = options if options is not None else load_label_options()
    try:
        validator = (validate_split_annotation if _options_schema_version(options) == SPLIT_SCHEMA_VERSION
                     else validate_repository_annotation)
        result = validator(annotation, options, require_complete=require_complete)
    except ValueError as error:
        raise AnnotationValidationError(str(error)) from None
    for value in result.values():
        if isinstance(value, str) and IDENTIFYING_NUMBERS.search(value):
            raise AnnotationValidationError("개인 식별 번호의 실제 값은 저장할 수 없습니다. 개인정보 포함 여부만 표시하세요.")
    return result


def validate_review_metadata(metadata: dict) -> dict:
    try:
        return validate_repository_metadata(metadata)
    except ValueError as error:
        raise AnnotationValidationError(str(error)) from None


class AnnotationStore:
    """initialize()는 명시적 준비 작업이며 get()/stats()는 파일을 만들지 않는다."""

    def __init__(self, db_path=DEFAULT_DB_PATH, options_path=DEFAULT_OPTIONS_PATH):
        self.db_path = Path(db_path)
        self.options_path = Path(options_path)

    @contextmanager
    def _connection(self, *, writable=False):
        mode = "rw" if writable else "ro"
        connection = sqlite3.connect(self.db_path.resolve().as_uri() + f"?mode={mode}",
                                     uri=True, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _has_table(connection, name):
        return connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone() is not None

    def _pending(self, item_id):
        return {"item_id": item_id, "annotation": None, "status": "pending", "revision": 0,
                "updated_at": None, "model": None,
                "schema_version": _options_schema_version(load_label_options(self.options_path)),
                "review_metadata": {key: None for key in REVIEW_METADATA_FIELDS},
                "schema_compatible": False, "validation_errors": []}

    def _decode(self, row, options=None):
        options = options if options is not None else load_label_options(self.options_path)
        expected_version = _options_schema_version(options)
        row = dict(row)
        annotation = json.loads(row["annotation_json"])
        version = row.get("schema_version", "2.0")
        metadata = {key: None for key in REVIEW_METADATA_FIELDS}
        metadata.update(json.loads(row.get("review_metadata_json", "{}")))
        errors = []
        if version != expected_version:
            field_count = 9 if expected_version == SPLIT_SCHEMA_VERSION else 8
            errors.append(f"현재 검수 저장소의 공통 {field_count}개 필드 형식과 다른 판독 결과입니다.")
        else:
            try:
                validate_annotation(annotation, options, require_complete=True)
            except AnnotationValidationError as error:
                errors.append(str(error))
        return {"item_id": row["item_id"], "annotation": annotation,
                "status": row["status"], "revision": row["revision"],
                "updated_at": row["updated_at"], "model": row["model"],
                "schema_version": version, "review_metadata": metadata,
                "schema_compatible": not errors, "validation_errors": errors}

    @staticmethod
    def _validate_item_id(item_id):
        if isinstance(item_id, bool) or not isinstance(item_id, int) or item_id < 1:
            raise AnnotationNotFound("습득물을 찾을 수 없습니다.")

    def initialize(self):
        """기존 found_items DB에 현재 라벨·변경 이력 테이블만 생성한다."""
        if not self.db_path.is_file():
            raise AnnotationNotInitialized("먼저 습득물 DB를 준비하세요.")
        with self._connection(writable=True) as connection:
            if not self._has_table(connection, "found_items"):
                raise AnnotationNotInitialized("습득물 테이블이 없습니다.")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS item_annotations (
                    item_id INTEGER PRIMARY KEY REFERENCES found_items(id) ON DELETE CASCADE,
                    annotation_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed')),
                    revision INTEGER NOT NULL CHECK (revision > 0),
                    updated_at TEXT NOT NULL,
                    model TEXT,
                    schema_version TEXT NOT NULL DEFAULT '2.0',
                    review_metadata_json TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS annotation_history (
                    id INTEGER PRIMARY KEY,
                    item_id INTEGER NOT NULL,
                    annotation_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed')),
                    revision INTEGER NOT NULL CHECK (revision > 0),
                    updated_at TEXT NOT NULL,
                    model TEXT,
                    schema_version TEXT NOT NULL DEFAULT '2.0',
                    review_metadata_json TEXT NOT NULL DEFAULT '{}',
                    UNIQUE (item_id, revision)
                );
                CREATE INDEX IF NOT EXISTS item_annotations_status_idx
                    ON item_annotations(status, item_id);
            """)
            for table in ("item_annotations", "annotation_history"):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                if "schema_version" not in columns:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN schema_version TEXT NOT NULL DEFAULT '2.0'")
                if "review_metadata_json" not in columns:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN review_metadata_json TEXT NOT NULL DEFAULT '{{}}'")
        return self

    def get(self, item_id):
        self._validate_item_id(item_id)
        if not self.db_path.is_file():
            raise AnnotationNotFound("습득물을 찾을 수 없습니다.")
        with self._connection() as connection:
            connection.execute("BEGIN")
            if (not self._has_table(connection, "found_items")
                    or connection.execute("SELECT 1 FROM found_items WHERE id = ?", (item_id,)).fetchone() is None):
                raise AnnotationNotFound("습득물을 찾을 수 없습니다.")
            if not self._has_table(connection, "item_annotations"):
                return self._pending(item_id)
            row = connection.execute("SELECT * FROM item_annotations WHERE item_id = ?", (item_id,)).fetchone()
            return self._decode(row) if row else self._pending(item_id)

    def save(self, item_id, annotation, status="draft", expected_revision=0, model=None,
             schema_version=_UNSET_SCHEMA_VERSION, review_metadata=None):
        self._validate_item_id(item_id)
        if status not in ("draft", "reviewed"):
            raise AnnotationValidationError("저장 상태는 draft 또는 reviewed여야 합니다.")
        if (isinstance(expected_revision, bool) or not isinstance(expected_revision, int)
                or expected_revision < 0):
            raise AnnotationValidationError("expected_revision은 0 이상의 정수여야 합니다.")
        if model is not None and (not isinstance(model, str) or not model.strip() or len(model) > 200):
            raise AnnotationValidationError("model은 모델명 문자열 또는 null이어야 합니다.")
        options = load_label_options(self.options_path)
        expected_version = _options_schema_version(options)
        if schema_version is _UNSET_SCHEMA_VERSION:
            schema_version = expected_version
        if schema_version != expected_version:
            raise AnnotationValidationError(f"이 검수 저장소는 schema_version {expected_version}만 저장할 수 있습니다.")
        if review_metadata is not None and not isinstance(review_metadata, dict):
            raise AnnotationValidationError("review_metadata는 객체여야 합니다.")
        prepared = validate_annotation(annotation, options,
                                       require_complete=status == "reviewed")
        if not self.db_path.is_file():
            raise AnnotationNotFound("습득물을 찾을 수 없습니다.")
        with self._connection(writable=True) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if not self._has_table(connection, "item_annotations") or not self._has_table(connection, "annotation_history"):
                raise AnnotationNotInitialized("검수 저장소를 먼저 initialize() 하세요.")
            for table in ("item_annotations", "annotation_history"):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                if not {"schema_version", "review_metadata_json"}.issubset(columns):
                    raise AnnotationNotInitialized("검수 저장소를 먼저 initialize() 하세요.")
            incompatible = connection.execute(
                "SELECT schema_version FROM item_annotations "
                "WHERE schema_version IN ('4.0', '5.0') AND schema_version <> ? LIMIT 1",
                (expected_version,),
            ).fetchone()
            if incompatible:
                raise AnnotationValidationError(
                    f"DB의 판독 버전 {incompatible['schema_version']}과 옵션 버전 {expected_version}이 달라 저장할 수 없습니다.")
            if connection.execute("SELECT 1 FROM found_items WHERE id = ?", (item_id,)).fetchone() is None:
                raise AnnotationNotFound("습득물을 찾을 수 없습니다.")
            existing = connection.execute("SELECT * FROM item_annotations WHERE item_id = ?", (item_id,)).fetchone()
            current_revision = existing["revision"] if existing else 0
            if current_revision != expected_revision:
                raise AnnotationConflict(current_revision)
            metadata = json.loads(existing["review_metadata_json"]) if existing else {}
            if review_metadata is not None:
                metadata.update(review_metadata)
            metadata["has_personal_info"] = prepared["has_personal_info"]
            metadata = validate_review_metadata(metadata)
            record = {"item_id": item_id, "annotation_json": json.dumps(prepared, ensure_ascii=False, allow_nan=False),
                      "status": status, "revision": current_revision + 1,
                      "updated_at": datetime.now(timezone.utc).isoformat(),
                      "model": model.strip() if model is not None else None,
                      "schema_version": schema_version,
                      "review_metadata_json": json.dumps(metadata, ensure_ascii=False, allow_nan=False)}
            connection.execute("""
                INSERT INTO item_annotations (item_id, annotation_json, status, revision, updated_at, model,
                                              schema_version, review_metadata_json)
                VALUES (:item_id, :annotation_json, :status, :revision, :updated_at, :model,
                        :schema_version, :review_metadata_json)
                ON CONFLICT(item_id) DO UPDATE SET annotation_json = excluded.annotation_json,
                    status = excluded.status, revision = excluded.revision,
                    updated_at = excluded.updated_at, model = excluded.model,
                    schema_version = excluded.schema_version, review_metadata_json = excluded.review_metadata_json
            """, record)
            connection.execute("""
                INSERT INTO annotation_history (item_id, annotation_json, status, revision, updated_at, model,
                                                schema_version, review_metadata_json)
                VALUES (:item_id, :annotation_json, :status, :revision, :updated_at, :model,
                        :schema_version, :review_metadata_json)
            """, record)
            return self._decode(record, options)

    def stats(self):
        empty = {"total": 0, "pending": 0, "draft": 0, "reviewed": 0}
        if not self.db_path.is_file():
            return empty
        with self._connection() as connection:
            connection.execute("BEGIN")
            if not self._has_table(connection, "found_items"):
                return empty
            total = connection.execute("SELECT count(*) FROM found_items").fetchone()[0]
            if not self._has_table(connection, "item_annotations"):
                return {**empty, "total": total, "pending": total}
            rows = connection.execute("""
                SELECT coalesce(a.status, 'pending') AS status, count(*) AS count
                FROM found_items f LEFT JOIN item_annotations a ON a.item_id = f.id
                GROUP BY coalesce(a.status, 'pending')
            """).fetchall()
            return {**empty, "total": total, **{row["status"]: row["count"] for row in rows}}
