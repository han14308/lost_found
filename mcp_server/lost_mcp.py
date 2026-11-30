"""습득물 공고 MCP 서버. 공고 읽기는 Resource, 공고 게시는 Tool.

게시된 공고는 Postgres(Supabase) notices 테이블에 항목별 칸으로 저장한다.
매칭에서 분류·습득일·색상으로 바로 거를 수 있게 공통 항목은 칸으로, 분류마다 다른 특징만 jsonb로 둔다.
같은 DATABASE_URL을 쓰는 팀원끼리 같은 공고를 본다.
"""
import os
from datetime import date

import psycopg
from dotenv import load_dotenv
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from mcp_server.subway import lookup_station as subway_lookup_station

load_dotenv()                                     # 따로 켜지는 프로세스라 .env를 직접 읽음 (프로젝트 루트에서 실행)
DB_URL = os.environ["DATABASE_URL"]

mcp = MCPServer("lost_found")

def initialize():
    with psycopg.connect(DB_URL) as conn:
        conn.execute("""
            create table if not exists notices (
                notice_id    text primary key,            -- F-0001
                category     text not null,               -- 대분류 (경찰민원24)
                sub_category text not null default '',    -- 소분류
                item_name    text not null,               -- 물품명
                color        text not null,               -- 색상 코드 (categories.COLORS)
                found_date   date not null,               -- 습득일 → 매칭 기간 거르기
                place        text not null,               -- 습득 장소
                org          text not null,               -- 보관 기관
                tel          text not null default '',
                owner        text not null default '-',   -- 분실자명 (처음·끝 글자만, 예: 김*윤)
                content      text not null,               -- 상세내용 문장 (notice_text)
                photo        text not null default '',    -- 가린 사진 주소
                features     jsonb not null default '{}', -- 공개 특징 (분류마다 항목이 달라 jsonb)
                prepare      jsonb not null default '[]', -- 방문 전 준비 (확인 방법 목록)
                verify       jsonb not null default '{}', -- 본인확인용 특징. Resource로 내보내지 않음
                created_at   timestamptz not null default now()
            )""")
        conn.execute("alter table notices enable row level security")   # Supabase 공개 API(anon)로는 못 읽게


@mcp.tool()
def lookup_station(place: str) -> dict:
    """장소의 수도권 지하철 역명·역 코드·노선 후보를 공식 노선도에서 조회한다. 읽기 전용."""
    return subway_lookup_station(place)


# Resource로 내보내는 칸 (verify, created_at은 뺌)
PUBLIC_COLUMNS = ("notice_id, category, sub_category, item_name, color, found_date, place, org, tel, "
                  "owner, content, photo, features, prepare")


@mcp.resource("lost://notices/{notice_id}", mime_type="application/json")
def notice_info(notice_id: str) -> dict:
    """게시된 습득물 공고 한 건: 분류, 물품명, 색상, 습득일, 습득장소, 접수기관, 공개 특징, 상세내용."""
    with psycopg.connect(DB_URL, row_factory=dict_row) as conn:   # dict_row: 한 줄을 {칸 이름: 값} dict로 받음
        row = conn.execute(f"select {PUBLIC_COLUMNS} from notices where notice_id = %s", (notice_id,)).fetchone()
    if row is None:
        raise ResourceError(f"{notice_id} 공고를 찾을 수 없습니다.")
    row["date"] = row.pop("found_date").isoformat()   # 화면·에이전트는 예전처럼 "date": "2026-11-26"으로 씀
    return row


@mcp.tool()
def publish_notice(notice: dict, verify_features: dict) -> dict:
    """습득물 공고를 게시한다. 데이터가 바뀌므로 담당자 승인을 받은 뒤에만 호출한다."""
    with psycopg.connect(DB_URL) as conn:
        conn.execute("LOCK TABLE notices IN SHARE ROW EXCLUSIVE MODE")
        count = conn.execute("select count(*) from notices").fetchone()[0]
        number = conn.execute("select coalesce(max(substring(notice_id from 3)::bigint), 0) + 1 "
                              "from notices where notice_id ~ '^F-[0-9]+$'").fetchone()[0]
        notice_id = f"F-{number:04d}"
        conn.execute("""
            insert into notices (notice_id, category, sub_category, item_name, color, found_date, place, org,
                                 tel, owner, content, photo, features, prepare, verify)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (notice_id, notice["category"], notice.get("sub_category", ""), notice["item_name"], notice.get("color", notice.get("features", {}).get("색상", "")),
             date.fromisoformat(notice["date"]), notice["place"], notice.get("org", ""), notice.get("tel", ""),
             notice.get("owner", "-"), notice.get("content", ""), notice.get("photo", ""),
             Jsonb(notice.get("features", {})), Jsonb(notice.get("prepare", [])), Jsonb(verify_features)))
    return {"notice_id": notice_id, "count": count + 1}


if __name__ == "__main__":
    initialize()
    mcp.run("streamable-http", port=8801)        # http://127.0.0.1:8801/mcp
