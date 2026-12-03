"""User-provided hints adapted to the 17-major / 86-minor evaluation taxonomy.

This is a separate, not-yet-evaluated prompt variant. The baseline runner and
its exact category-list + MULTI_RULE prompt remain unchanged.
"""
import json
from major_schema17_categories_multi import CATEGORIES, MULTI_RULE

SUB_HINTS = {
    "귀금속": "진짜 금·은인지와 상관없이 반지·목걸이·귀걸이·팔찌·브로치 같은 장신구와 손목시계(스마트워치 제외)",
    "지갑": "반지갑=반으로 접는 손바닥 크기, 장지갑=지폐를 펴서 넣는 긴 지갑(여권지갑 포함), "
            "카드지갑=카드 몇 장만 들어가는 얇은 케이스(목걸이형·휴대폰 부착형 포함), 동전지갑=손바닥보다 작은 지퍼·똑딱이 주머니",
    "가방": "파우치=동전지갑보다 큰 지퍼 주머니(화장품·잡동사니용, 노트북 슬리브 포함)",
    "도서용품": "학습서적=교재·문제집·수험서·전공서·어학책, 소설=소설·시·에세이 등 문학, 기타서적=종류를 알 수 없는 책",
    "서류": "봉투·파일·출력물·영수증 같은 종이 문서",
    "증명서": "신분증=주민등록증·외국 신분증, 외국인등록증=외국인등록증, 기타=자격증·졸업장·상장 등 개인 증명서",
    "현금·유가증권": "현금=원화 지폐·동전, 수표=수표·자기앞수표, 외화=외국 통화, "
                     "상품권=종이 상품권과 상품권 봉투, 통장=은행 통장, 복권=로또·즉석복권, 어음·채권도 이 대분류에 포함",
    "카드": "신용(체크)카드=은행·카드사 IC칩 카드, 교통카드=티머니·캐시비·POP 등 선불 교통카드, "
            "기프트카드=스타벅스 카드 같은 충전식·선물 카드, 기타카드=회원·포인트·도서관 카드",
    "전자기기": "보조배터리=휴대용 충전 배터리, 전자담배=액상·궐련형 기기(립스틱·USB처럼 생긴 것 포함), "
                "태블릿=아이패드·갤럭시탭, 노트북=제조사와 상관없이 모든 노트북, "
                "데스크톱·모니터=PC 본체·모니터·키보드, 기타용품=마우스·USB·하드디스크·선풍기 등",
    "휴대폰": "제조사와 상관없이 휴대폰·키즈폰·무선전화기·무전기 (태블릿·스마트워치·이어폰은 전자기기)",
    "자동차": "자동차열쇠=스마트키·차·오토바이 열쇠, 기타용품=블랙박스·거치대·오토바이 헬멧",
    "의류": "옷(상의·하의·외투)=상의·하의·외투와 영유아 옷을 통합, 기타의류=양말 등 나머지 의복 소품",
    "기타물품": "화장품=립스틱·립밤·쿠션·향수·틴트, 텀블러·물병=보온병·텀블러·물통",
}

assert set(SUB_HINTS) <= set(CATEGORIES['category'])

MAJOR_PROMPT = (
    json.dumps(CATEGORIES, ensure_ascii=False, indent=2)
    + "\n\n" + MULTI_RULE
    + "\n\n" + json.dumps({"SUB_HINTS": SUB_HINTS}, ensure_ascii=False, indent=2)
)


if __name__ == '__main__':
    print(MAJOR_PROMPT)
