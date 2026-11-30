"""접수 전용 테이블을 SOURCE_DATABASE_URL에서 DATABASE_URL로 복사한다.

기본은 건수 확인. 양쪽 봇을 중지한 뒤 --apply로 실행한다.
대상에 다른 접수 데이터가 있으면 덮어쓰지 않고 전체 이관을 중단한다.
"""
import argparse
import base64
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app import intake_store, telegram_store

TABLES = {
    "intake_photos": ("draft_id",),
    "lost_reports": ("id",),
    "kakao_intake_sessions": ("bot_id", "user_id"),
    "kakao_intake_events": ("event_id",),
    "telegram_intake_sessions": ("bot_id", "user_id"),
    "telegram_intake_updates": ("bot_id", "update_id"),
    "telegram_polling_offsets": ("bot_id",),
}


def snapshot(conn):
    result = {}
    for table, keys in TABLES.items():
        if conn.execute("SELECT to_regclass(%s) AS name", (table,)).fetchone()["name"] is None:
            if table == "intake_photos":
                result[table] = []  # 사진 기능 추가 전 DB도 이관할 수 있다.
                continue
            raise RuntimeError(f"원본 테이블이 없습니다: {table}")
        result[table] = conn.execute(sql.SQL("SELECT * FROM {} ORDER BY {}").format(
            sql.Identifier(table), sql.SQL(",").join(map(sql.Identifier, keys)))).fetchall()
    return result


def copy_intake(source, target, *, apply=False, backup=None):
    """독립된 연결 두 개를 받는다. 잠금·백업·복사를 끝내야 커밋된다."""
    with source.transaction(), target.transaction():
        # 이관 중 원본 쓰기를 막되 읽기와 기존 데이터는 유지한다.
        source.execute("SET LOCAL lock_timeout = '5s'")
        present = [table for table in TABLES if source.execute(
            "SELECT to_regclass(%s) AS name", (table,)).fetchone()["name"] is not None]
        source.execute(sql.SQL("LOCK TABLE {} IN SHARE MODE").format(
            sql.SQL(",").join(map(sql.Identifier, present))))
        rows = snapshot(source)
        counts = {table: len(data) for table, data in rows.items()}
        if not apply:
            return {"status": "dry-run", "counts": counts}

        # 대상의 DDL·모든 데이터 복사·시퀀스 변경은 한 트랜잭션이다.
        target.execute("SET LOCAL lock_timeout = '5s'")
        intake_store.create_tables(target)
        telegram_store.create_tables(target)
        target.execute(sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(
            sql.SQL(",").join(map(sql.Identifier, TABLES))))
        existing = snapshot(target)
        if any(existing.values()):
            if existing == rows:
                return {"status": "unchanged", "counts": counts}
            raise RuntimeError("대상 DB에 다른 접수 데이터가 있습니다. 덮어쓰지 않았습니다.")

        sequence = source.execute("SELECT pg_get_serial_sequence('lost_reports','id') AS name").fetchone()["name"]
        seq_state = source.execute(sql.SQL("SELECT last_value,is_called FROM {}").format(
            sql.Identifier(*sequence.split(".")))).fetchone()
        next_id = max(max((r["id"] for r in rows["lost_reports"]), default=0) + 1,
                      seq_state["last_value"] + int(seq_state["is_called"]))
        if backup is not None:
            backup = Path(backup)
            backup.parent.mkdir(parents=True, exist_ok=True)
            with backup.open("x", encoding="utf-8") as file:
                json.dump({"tables": rows, "next_report_id": next_id}, file,
                          ensure_ascii=False, indent=2, default=lambda value:
                          {"base64": base64.b64encode(value).decode("ascii")} if isinstance(value, bytes) else str(value))

        for table, records in rows.items():
            if not records:
                continue
            columns = list(records[0])
            query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table), sql.SQL(",").join(map(sql.Identifier, columns)),
                sql.SQL(",").join(sql.Placeholder() for _ in columns))
            json_columns = {col.name for col in source.execute(
                sql.SQL("SELECT * FROM {} LIMIT 0").format(sql.Identifier(table))).description
                if col.type_code == 3802}
            with target.cursor() as cursor:
                cursor.executemany(query, [tuple(Jsonb(r[c]) if c in json_columns and r[c] is not None else r[c]
                                                 for c in columns) for r in records])
        if snapshot(target) != rows:
            raise RuntimeError("이관 데이터 검증에 실패했습니다. 전체 복사를 취소합니다.")
        sequence = target.execute("SELECT pg_get_serial_sequence('lost_reports','id') AS name").fetchone()["name"]
        # setval은 롤백되지 않으므로 트랜잭션으로 되돌릴 수 있는 RESTART를 사용한다.
        target.execute(sql.SQL("ALTER SEQUENCE {} RESTART WITH {}").format(
            sql.Identifier(*sequence.split(".")), sql.Literal(next_id)))
        return {"status": "copied", "counts": counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    if not os.getenv("SOURCE_DATABASE_URL") or not os.getenv("DATABASE_URL"):
        parser.error("SOURCE_DATABASE_URL과 DATABASE_URL을 설정하세요.")
    backup = args.backup or Path("data") / ("intake-backup-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    try:
        with psycopg.connect(os.environ["SOURCE_DATABASE_URL"], row_factory=dict_row, connect_timeout=10) as source:
            with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=10) as target:
                result = copy_intake(source, target, apply=args.apply, backup=backup)
        print(json.dumps(result, ensure_ascii=False))
        if result["status"] == "copied":
            print(f"백업: {backup}")
    except RuntimeError as exc:
        parser.exit(1, str(exc) + "\n")
    except Exception as exc:
        # 연결 오류에는 DB 주소·계정·서버 응답이 포함될 수 있다.
        parser.exit(1, f"이관 실패 ({type(exc).__name__}). DB 연결과 테이블 권한을 확인하세요.\n")


if __name__ == "__main__":
    main()
