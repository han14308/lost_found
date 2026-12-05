"""17개 대분류 이름과 사용자가 지정한 MULTI_RULE만 포함."""
import json

CATEGORIES = {'category': ['가방',
              '귀금속',
              '도서용품',
              '서류',
              '산업용품',
              '쇼핑백',
              '스포츠용품',
              '악기',
              '현금·유가증권',
              '의류',
              '자동차',
              '전자기기',
              '지갑',
              '증명서',
              '카드',
              '휴대폰',
              '기타물품']}

MULTI_RULE = '사진에 물품이 여러 개면 가장 가치가 높은 하나를 대표 물품으로 정하세요 (대략 현금·유가증권 > 휴대폰·컴퓨터·전자기기 > 귀금속 > 지갑·가방 > 신분증·카드 > 그 밖의 물품).'

MAJOR_PROMPT = json.dumps(CATEGORIES, ensure_ascii=False, indent=2) + "\n\n" + MULTI_RULE
