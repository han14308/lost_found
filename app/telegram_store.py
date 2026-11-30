"""텔레그램 대화와 update_id를 저장한다. 확정 신고는 기존 lost_reports를 공유한다."""
from contextlib import contextmanager
import hashlib

from psycopg.types.json import Jsonb

from agents.lost_schema import LostReport
from app import intake_store as common
from app.intake_photos import save_photo


def initialize():
    common.initialize()
    with common.connect() as conn:
        create_tables(conn)


def create_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS telegram_intake_sessions (
        bot_id TEXT NOT NULL, user_id TEXT NOT NULL, state JSONB NOT NULL,
        last_reply JSONB NOT NULL, PRIMARY KEY (bot_id, user_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS telegram_intake_updates (
        bot_id TEXT NOT NULL, update_id BIGINT NOT NULL, reply JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY (bot_id, update_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS telegram_polling_offsets (
        bot_id TEXT PRIMARY KEY, next_offset BIGINT NOT NULL)""")
    # Supabase의 공개 API로 대화·본인확인 정보를 읽을 수 없게 한다.
    conn.execute("ALTER TABLE telegram_intake_sessions ENABLE ROW LEVEL SECURITY")
    conn.execute("ALTER TABLE telegram_intake_updates ENABLE ROW LEVEL SECURITY")
    conn.execute("ALTER TABLE telegram_polling_offsets ENABLE ROW LEVEL SECURITY")


@contextmanager
def bot_lock(bot_id):
    # 같은 봇의 폴러만 막는다. 카카오 서버와 다른 텔레그램 봇은 함께 실행할 수 있다.
    with common.connect() as conn:
        schema = conn.execute("SELECT current_schema() AS name").fetchone()["name"]
        key = int.from_bytes(hashlib.sha256(f"{schema}:{bot_id}".encode()).digest()[:8], signed=True)
        if not conn.execute("SELECT pg_try_advisory_lock(%s) AS ok", (key,)).fetchone()["ok"]:
            raise RuntimeError("같은 텔레그램 봇이 이미 실행 중입니다.")
        conn.commit()
        yield


def session(bot_id, user_id):
    with common.connect() as conn:
        return conn.execute("SELECT state,last_reply FROM telegram_intake_sessions WHERE bot_id=%s AND user_id=%s",
                            (bot_id, user_id)).fetchone()


def previous_reply(bot_id, update_id):
    with common.connect() as conn:
        row = conn.execute("SELECT reply FROM telegram_intake_updates WHERE bot_id=%s AND update_id=%s",
                           (bot_id, update_id)).fetchone()
        return row["reply"] if row else None


def save(bot_id, update_id, user_id, answer, turn=None):
    """신고·대화·처리 결과를 한 번에 저장한다. 전송 재시도 시 AI를 다시 호출하지 않는다."""
    with common.connect() as conn:
        inserted = conn.execute("""INSERT INTO telegram_intake_updates (bot_id,update_id,reply)
            VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING update_id""",
            (bot_id, update_id, Jsonb(answer))).fetchone()
        if not inserted:
            return conn.execute("SELECT reply FROM telegram_intake_updates WHERE bot_id=%s AND update_id=%s",
                                (bot_id, update_id)).fetchone()["reply"]
        if turn is not None:
            state = turn.state
            if turn.submit:
                fields = LostReport.model_validate(state["fields"]).model_dump(mode="json", exclude_none=True)
                conn.execute("""INSERT INTO lost_reports (draft_id,bot_id,user_id,fields) VALUES (%s,%s,%s,%s)
                    ON CONFLICT (draft_id) DO NOTHING""", (state["draft_id"], bot_id, user_id, Jsonb(fields)))
                number = conn.execute("SELECT id FROM lost_reports WHERE draft_id=%s", (state["draft_id"],)).fetchone()["id"]
                state["report_id"] = f"L-{number:06d}"
                answer = {**answer, "text": answer["text"].replace("{report_id}", state["report_id"])}
            save_photo(conn, turn, bot_id, user_id)
            conn.execute("""INSERT INTO telegram_intake_sessions (bot_id,user_id,state,last_reply) VALUES (%s,%s,%s,%s)
                ON CONFLICT (bot_id,user_id) DO UPDATE SET state=EXCLUDED.state,last_reply=EXCLUDED.last_reply""",
                (bot_id, user_id, Jsonb(state), Jsonb(answer)))
            conn.execute("UPDATE telegram_intake_updates SET reply=%s WHERE bot_id=%s AND update_id=%s",
                         (Jsonb(answer), bot_id, update_id))
    return answer


def offset(bot_id):
    with common.connect() as conn:
        row = conn.execute("SELECT next_offset FROM telegram_polling_offsets WHERE bot_id=%s", (bot_id,)).fetchone()
        return row["next_offset"] if row else 0


def advance(bot_id, next_offset):
    with common.connect() as conn:
        conn.execute("""INSERT INTO telegram_polling_offsets (bot_id,next_offset) VALUES (%s,%s)
            ON CONFLICT (bot_id) DO UPDATE SET next_offset=EXCLUDED.next_offset""", (bot_id, next_offset))
