"""습득물 공고 표준화 멀티에이전트 그래프 (LangGraph).

registration → verification ─(불일치, 재시도 남음)→ registration
                            └→ privacy → approval(interrupt, 담당자 결정)
                                          ├ 승인 / 수정후승인 → 게시 → END
                                          ├ 수정요청 → registration (상한 넘으면 approval에서 다시 대기)
                                          └ 폐기 → END
"""
import os

from langgraph.checkpoint.postgres import PostgresSaver   # pip: langgraph-checkpoint-postgres
from langgraph.graph import END, START, StateGraph
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from agents.nodes import approval, privacy, registration, verification
from agents.state import NoticeState

MAX_RETRY = 2                                     # 검증 실패 시 재추출 상한 (노션: 초안 값)


def after_verification(state):
    if not state["problems"]:
        return "privacy"
    return "registration" if state["tries"] <= MAX_RETRY else "privacy"   # 상한 넘으면 문제를 달고 담당자에게


def after_approval(state):
    return {"revising": "registration", "revise_limit": "approval"}.get(state["status"], "end")


def assemble(checkpointer=None):
    builder = StateGraph(NoticeState)
    for name, fn in [("registration", registration), ("verification", verification),
                     ("privacy", privacy), ("approval", approval)]:
        builder.add_node(name, fn)
    builder.add_edge(START, "registration")
    builder.add_edge("registration", "verification")
    builder.add_conditional_edges("verification", after_verification,
                                  {"registration": "registration", "privacy": "privacy"})
    builder.add_edge("privacy", "approval")
    builder.add_conditional_edges("approval", after_approval,
                                  {"registration": "registration", "approval": "approval", "end": END})
    return builder.compile(checkpointer=checkpointer)


# InMemorySaver는 재시작하면 사라짐 → 수업에서는 SqliteSaver(내 컴퓨터 파일)로 이어 갔다.
# 팀원끼리 승인 대기 건을 서로 이어 받으려면 State도 같은 DB에 있어야 해서 PostgresSaver(Supabase)로 바꿈.
# 쓰는 법은 SqliteSaver와 같다: checkpointer를 compile에 넘기고, invoke 때 thread_id를 준다.
# `with PostgresSaver.from_conn_string(...)`은 블록이 끝나면 닫히므로, 서버처럼 계속 켜 두는 곳에서는 연결 풀을 직접 넘긴다.
pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=5, open=True,   # 대기열 스레드(MAX_RUNNING=5)가 나눠 씀. 평소엔 1개만 열어 둠
                      kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row})   # PostgresSaver가 요구하는 설정
checkpointer = PostgresSaver(pool)
checkpointer.setup()                              # 체크포인트 테이블이 없으면 만듦 (있으면 그대로)
with pool.connection() as conn:                   # State에 습득자명·초안이 들어 있음 → Supabase 공개 API(anon)로는 못 읽게
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"):
        conn.execute(f"alter table {table} enable row level security")
graph = assemble(checkpointer)                    # interrupt에는 checkpointer + thread_id가 필수
