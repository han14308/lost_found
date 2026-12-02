"""습득물 공고 표준화 멀티에이전트 그래프 (LangGraph).

registration → classification_complete → privacy → approval
소분류 에이전트의 대분류 불일치 → revision(공통 예산 1회) → registration
최종 검증기는 기본 경로에서 제외하고 비교 실험에서만 명시적으로 활성화한다.
assemble(major_review=True)는 대분류 → 대분류 전용 검증 → 소분류 실험 경로다.
approval에서 담당자 결정을 기다린다(interrupt).
승인 / 수정후승인 → 게시 → END; 수정요청 → registration(별도 상한); 폐기 → END.
"""
from contextlib import contextmanager
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from agents.nodes import approval, privacy, registration, verification, complete_without_verification
from agents.state import NoticeState
from app.storage import database_url

from agents.retry_policy import (after_registration, after_revision, after_verification,
                                 reserve_revision)


def after_approval(state):
    return {"revising": "registration", "revise_limit": "approval", "publish_retry": "approval"}.get(state["status"], "end")


def assemble(checkpointer=None, *, enable_verification=False, major_review=False):
    if major_review:
        if enable_verification:
            raise ValueError("Choose either major-only review or legacy final verification")
        from agents.major_review import assemble as assemble_major_review
        return assemble_major_review(checkpointer, privacy=privacy, approval=approval, after_approval=after_approval)
    builder = StateGraph(NoticeState)
    for name, fn in [("registration", registration),
                     ("revision", reserve_revision), ("privacy", privacy), ("approval", approval)]:
        builder.add_node(name, fn)
    if enable_verification:
        builder.add_node("verification", verification)
    else:
        builder.add_node("classification_complete", complete_without_verification)
    def next_classification(state):
        destination = after_registration(state)
        if destination == "verification" and not enable_verification:
            return "classification_complete"
        return destination
    builder.add_edge(START, "registration")
    destination = "verification" if enable_verification else "classification_complete"
    builder.add_conditional_edges("registration", next_classification,
                                  {"revision": "revision", destination: destination})
    builder.add_conditional_edges("revision", after_revision,
                                  {"registration": "registration", "privacy": "privacy"})
    if enable_verification:
        builder.add_conditional_edges("verification", after_verification,
                                      {"revision": "revision", "privacy": "privacy"})
    else:
        builder.add_edge("classification_complete", "privacy")
    builder.add_edge("privacy", "approval")
    builder.add_conditional_edges("approval", after_approval,
                                  {"registration": "registration", "approval": "approval", "end": END})
    return builder.compile(checkpointer=checkpointer)


@contextmanager
def checkpoint_lifespan():
    url = database_url()
    if not url:
        path = Path("data/checkpoints.sqlite")
        path.parent.mkdir(parents=True, exist_ok=True)
        with SqliteSaver.from_conn_string(str(path)) as saver:
            yield saver
        return

    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    options = {"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row, "connect_timeout": 10}
    with psycopg.connect(url, **options) as conn:
        # Prevent concurrent graph starts from applying the same checkpoint migration.
        conn.execute("SELECT pg_advisory_lock(740121082)")
        PostgresSaver(conn).setup()
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"):
            conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    with ConnectionPool(url, min_size=1, max_size=5, kwargs=options, open=False) as pool:
        yield PostgresSaver(pool)
