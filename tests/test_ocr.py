"""OCR 가리기 규칙 (모델 없이). 실행(프로젝트 루트에서): .venv/bin/python -m tests.test_ocr"""
from ocr.mask import kind_of

# 번호는 문서 여부와 상관없이 가림
assert kind_of("1234-5678-9012-3456", is_doc=False) == "번호"        # 카드번호
assert kind_of("11-12-123456-78", is_doc=False) == "번호"            # 운전면허번호
assert kind_of("900101-1234567", is_doc=False) == "번호"             # 주민등록번호
assert kind_of("010-2345-6789", is_doc=False) == "번호"

# 이름은 신분증·카드로 보일 때만
assert kind_of("홍길동", is_doc=True) == "이름"
assert kind_of("HONG GILDONG", is_doc=True) == "이름"
assert kind_of("홍길동", is_doc=False) is None                       # 일반 물건의 글자는 안 가림
assert kind_of("삼성", is_doc=False) is None
assert kind_of("주민등록증", is_doc=True) is None                     # 문서 이름표는 이름 아님
assert kind_of("성명", is_doc=True) is None

# 짧은 숫자(모델명·용량)는 안 가림
assert kind_of("iPhone 15", is_doc=False) is None
assert kind_of("256GB", is_doc=False) is None

# 카드: OCR이 4자리씩 쪼갠 번호 조각, 뒷면 CVC, 유효기간 (카드·신분증일 때만)
assert kind_of("1234", is_doc=True) == "번호"
assert kind_of("123", is_doc=True) == "번호"                         # CVC
assert kind_of("12/28", is_doc=True) == "번호"
assert kind_of("2024", is_doc=False) is None                         # 일반 물건 사진의 숫자는 그대로
assert kind_of("128GB", is_doc=True) is None                         # 다른 글자가 섞이면 안 가림
assert kind_of("AUTHORIZED SIGNATURE", is_doc=True) is None          # 카드에 인쇄된 문구는 이름 아님
assert kind_of("CREDIT CARD", is_doc=True) is None

# 여권: 번호(영문 섞임), 아래 기계판독줄, 한 단어씩 찍힌 영문 성·이름 (여권일 때만)
assert kind_of("M123A4567", is_doc=True) == "번호"
assert kind_of("PMKORHONG<<GILSOON<<<<<<<<", is_doc=True) == "이름"
assert kind_of("4123A45674K0R8808", is_doc=True) == "번호"           # OCR이 M을 4로 읽은 2행
assert kind_of("HONG", is_doc=True, is_passport=True) == "이름"
assert kind_of("HONG", is_doc=True) is None                          # 카드의 VISA 같은 한 단어는 안 가림
assert kind_of("KOR", is_doc=True, is_passport=True) is None
assert kind_of("SM-G991N", is_doc=False) is None                     # 일반 물건 모델명은 그대로
print("OCR 규칙 테스트 통과")
