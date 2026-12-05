"""Postgres schema compatible with develop's shared jobs and notices."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (thread_id TEXT PRIMARY KEY, data JSONB NOT NULL);
CREATE TABLE IF NOT EXISTS notices (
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
);
ALTER TABLE notices ADD COLUMN IF NOT EXISTS thread_id TEXT UNIQUE REFERENCES jobs(thread_id);
ALTER TABLE notices ADD COLUMN IF NOT EXISTS match_place TEXT;
CREATE INDEX IF NOT EXISTS notices_found_date ON notices(found_date, notice_id);
CREATE TABLE IF NOT EXISTS notice_embeddings (
    notice_id TEXT PRIMARY KEY REFERENCES notices(notice_id),
    model TEXT NOT NULL,
    vector TEXT NOT NULL
);
ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE notices ENABLE ROW LEVEL SECURITY;
ALTER TABLE notice_embeddings ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE VIEW registry_jobs WITH (security_invoker = true) AS
    SELECT thread_id, data::text AS payload, (data->>'created')::double precision AS created,
           data->>'status' AS status, data->>'notice_id' AS notice_id
    FROM jobs;

CREATE OR REPLACE VIEW registry_notices WITH (security_invoker = true) AS
    SELECT notice_id, thread_id, found_date, COALESCE(match_place, lower(btrim(place))) AS place,
           NULLIF(NULLIF(category, ''), '확인 불가') AS category,
           NULLIF(NULLIF(sub_category, ''), '확인 불가') AS sub_category,
           NULLIF(NULLIF(color, ''), '확인 불가') AS color,
           jsonb_build_object('notice_id', notice_id, 'category', category, 'sub_category', sub_category,
               'item_name', item_name, 'color', color, 'date', found_date, 'place', place, 'org', org,
               'tel', tel, 'owner', owner, 'content', content, 'photo', photo, 'features', features,
               'prepare', prepare)::text AS payload
    FROM notices;
"""
