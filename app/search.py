"""matching 텍스트 검색을 기존 Supabase 공고 테이블에 연결한다."""
from agents.categories import color_label
from agents.search_input import classify_name
from app import intake_store
from matching.app.embeddings import normalize, public_features, PERSONAL


def search(item_name, lost_date, place, *, color):
    category, sub_category = classify_name(item_name)
    query_place = normalize(place).casefold()
    query_color = color_label(color)
    # develop/matching과 같은 기준: 습득일 >= 분실일, 위치 부분일치, 분류/색상 일치.
    # 색상은 기존 공고의 '검정' 등 별칭까지 같은 표준 코드로 비교한다.
    with intake_store.connect() as conn:
        rows = conn.execute("""SELECT notice_id,item_name,category,sub_category,color,
            found_date,place,org,features,photo FROM notices
            WHERE found_date >= %s ORDER BY found_date,notice_id""", (lost_date,)).fetchall()
    notices = []
    for row in rows:
        if query_place not in normalize(row["place"]).casefold():
            continue
        if any(wanted and actual and actual != "확인 불가" and actual != wanted
               for wanted, actual in ((category, row["category"]), (sub_category, row["sub_category"]))):
            continue
        actual_color = color_label(row["color"])
        if actual_color and actual_color != query_color:
            continue
        row["date"] = row.pop("found_date").isoformat()
        row["features"] = public_features(row["features"])
        for key in ("item_name", "place", "org"):
            row[key] = "" if PERSONAL.search(row[key]) else normalize(row[key])
        notices.append(row)
    return {"mode": "text", "notices": notices}
