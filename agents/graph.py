"""기본: 원본 사진으로 Sol 동시분류·특징 추출 → 개인정보 마스킹 → 공개 설명문 → 승인.
과거 평가 경로는 pipeline="legacy" 또는 명시적 검증 옵션으로만 실행한다.
"""
import os
import atexit
from functools import lru_cache

from langgraph.checkpoint.postgres import PostgresSaver   # pip: langgraph-checkpoint-postgres
from langgraph.graph import END, START, StateGraph
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from agents.nodes import approval, privacy, registration, verification, complete_without_verification
from agents.state import NoticeState

from agents.retry_policy import (after_registration, after_revision, after_verification,
                                 reserve_revision)


def after_approval(state):
    return {"revising": "registration", "revise_limit": "approval"}.get(state["status"], "end")


def assemble(checkpointer=None, *, enable_verification=None, major_review=False, pipeline="joint"):
    """Default joint service flow; explicit legacy flags preserve old experiments."""
    if pipeline not in {"joint", "legacy"}:
        raise ValueError("Unknown pipeline")
    if pipeline == "joint" and enable_verification is None and not major_review:
        from agents.notice_pipeline import assemble as assemble_joint
        return assemble_joint(checkpointer, approval=approval)
    if major_review:
        if enable_verification:
            raise ValueError("Choose either major-only review or legacy final verification")
        from agents.major_review import assemble as assemble_major_review
        return assemble_major_review(checkpointer, privacy=privacy, approval=approval, after_approval=after_approval)
    builder = StateGraph(NoticeState)
    for name, fn in [("registration", registration),
                     ("revision", reserve_revision), ("privacy", privacy), ("approval", approval)]:
        builder.add_node(name, fn)
    destinations = {"revision": "revision"}
    if enable_verification is not False:
        builder.add_node("verification", verification)
        destinations["verification"] = "verification"
    if enable_verification is not True:
        builder.add_node("classification_complete", complete_without_verification)
        destinations["classification_complete"] = "classification_complete"

    def next_classification(state):
        destination = after_registration(state)
        if destination == "revision":
            return destination
        should_verify = enable_verification is True or (
            enable_verification is None and state.get("item", {}).get("category") == "기타물품"
        )
        return "verification" if should_verify else "classification_complete"

    builder.add_edge(START, "registration")
    builder.add_conditional_edges("registration", next_classification, destinations)
    builder.add_conditional_edges("revision", after_revision,
                                  {"registration": "registration", "privacy": "privacy"})
    if enable_verification is not False:
        builder.add_conditional_edges("verification", after_verification,
                                      {"revision": "revision", "privacy": "privacy"})
    if enable_verification is not True:
        builder.add_edge("classification_complete", "privacy")
    builder.add_edge("privacy", "approval")
    builder.add_conditional_edges("approval", after_approval,
                                  {"registration": "registration", "approval": "approval", "end": END})
    return builder.compile(checkpointer=checkpointer)


@lru_cache(maxsize=1)
def get_graph():
    """웹 작업 실행 시 develop와 같은 Postgres 체크포인터를 연다."""
    pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=5, open=True,
                          kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})
    atexit.register(pool.close)
    checkpointer = PostgresSaver(pool)
    checkpointer.setup()
    with pool.connection() as conn:
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"):
            conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    return assemble(checkpointer)
