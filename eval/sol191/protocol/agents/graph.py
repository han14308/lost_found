"""습득물 공고 표준화 멀티에이전트 그래프 (LangGraph).

registration → 기타물품: verification / 그 외: classification_complete → privacy → approval
소분류 에이전트의 대분류 불일치 → revision(공통 예산 1회) → registration
기본 경로에서는 대분류가 기타물품일 때만 최종 검증기를 호출한다.
assemble(major_review=True)는 대분류 → 대분류 전용 검증 → 소분류 실험 경로다.
approval에서 담당자 결정을 기다린다(interrupt).
승인 / 수정후승인 → 게시 → END; 수정요청 → registration(별도 상한); 폐기 → END.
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


def assemble(checkpointer=None, *, enable_verification=None, major_review=False):
    """None: 기타물품만 검증(기본), True: 전체 검증, False: 검증 생략."""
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
