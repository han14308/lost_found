"""사진 속 개인정보 가리기 (하네스: VLM에 보내기 전에 코드가 항상 실행).

1) OCR(EasyOCR)로 글자를 찾고, 번호·이름처럼 보이는 칸을 검게 칠한다.
2) 얼굴 검출(OpenCV YuNet)로 신분증 사진 속 얼굴을 검게 칠한다.
가린 사진은 '<원본이름>_masked.jpg'로 따로 저장하고, 원본은 그대로 둔다(담당자 확인용).
"""
import re
from pathlib import Path

from mcp_server.client import mask                # 번호 모양은 공고 가리기와 같은 규칙(휴대폰·카드·주민번호)

try:
    import cv2
    import easyocr
    import numpy as np
except ImportError:                               # requirements-ocr.txt를 안 깔았으면 원본 그대로 (서버는 계속 돎)
    cv2 = easyocr = None

MODELS = Path("data/models")                      # 모델 파일은 git에 안 올림 (data/는 .gitignore)
FACE_MODEL = MODELS / "face_detection_yunet_2023mar.onnx"   # 없으면 얼굴 가리기는 건너뜀

DIGITS = re.compile(r"\d[\d\s\-]{4,}\d")          # 숫자 6자리 이상: 면허번호·카드번호·여권번호 등
# 카드·신분증일 때만: OCR이 카드번호를 4자리씩 쪼개 읽은 조각, 뒷면 CVC 3자리, 유효기간(12/28)
DOC_DIGITS = re.compile(r"^\d{3,4}$|^\d{2}/\d{2}$")
NAME_KO = re.compile(r"^[가-힣]{2,4}$")            # 한글 이름 2~4글자
NAME_EN = re.compile(r"^[A-Z]{2,}( [A-Z]{2,}){1,2}$")   # 카드에 찍힌 영문 이름 (예: HONG GILDONG)
PASSPORT_NO = re.compile(r"[A-Z]\d{3}[A-Z]\d{4}", re.I)   # 한국 여권번호 M123A4567 (숫자가 6자리 이어지지 않아 DIGITS로는 안 잡힘)
MRZ = re.compile(r"<<|^(?=.*\d)[A-Z0-9<]{15,}$", re.I)    # 여권 아래 기계판독줄: 1행 이름(HONG<<GILDONG), 2행 번호·생년월일
NAME_ONE = re.compile(r"^[A-Z]{2,}$")              # 여권은 성·이름이 한 단어씩 따로 찍힘 (HONG / GILSOON)
# 신분증·카드로 보이는 단어. 이 중 하나라도 보일 때만 '이름' 규칙을 쓴다 (일반 물건의 '삼성' 같은 글자를 가리지 않게)
DOC_WORDS = ("주민등록증", "운전면허", "면허증", "여권", "PASSPORT", "성명", "체크", "신용", "CARD", "VALID", "VISA",
             "CVC", "CVV", "SIGNATURE", "AUTHORIZED", "서명")   # 뒷면 단어: 'CARD'가 없는 카드 뒷면도 카드로 보게
LABELS = {"주민등록증", "운전면허증", "면허증", "여권", "성명", "주소", "발급일", "종류", "조건", "적성검사",
          "갱신기간", "경찰청장", "대한민국", "체크카드", "신용카드",
          "CREDIT CARD", "DEBIT CARD", "CHECK CARD", "VALID THRU", "AUTHORIZED SIGNATURE",
          "PASSPORT", "PM", "KOR", "REPUBLIC OF KOREA"}   # 문서에 늘 찍힌 글자: 이름이 아님

_reader = None


def reader():
    """EasyOCR 모델은 무거워서 처음 한 번만 불러 둔다 (몇 초 걸림)."""
    global _reader
    if _reader is None:
        _reader = easyocr.Reader(["ko", "en"], gpu=False, model_storage_directory=str(MODELS / "easyocr"))
    return _reader


def kind_of(text: str, is_doc: bool, is_passport: bool = False) -> str | None:
    """이 글자가 가려야 할 개인정보면 종류를, 아니면 None."""
    t = text.strip()
    if mask(t) != t or DIGITS.search(t) or PASSPORT_NO.search(t):
        return "번호"
    if is_doc and DOC_DIGITS.match(t):            # 카드에서는 짧은 숫자도 번호 조각·CVC일 수 있음
        return "번호"
    if is_doc and MRZ.search(t):
        return "이름" if "<<" in t else "번호"
    if is_doc and t not in LABELS and (NAME_KO.match(t) or NAME_EN.match(t) or is_passport and NAME_ONE.match(t)):
        return "이름"
    return None


def find_faces(img) -> list[list[int]]:
    if not FACE_MODEL.exists():
        return []
    h, w = img.shape[:2]
    detector = cv2.FaceDetectorYN.create(str(FACE_MODEL), "", (w, h))
    _, faces = detector.detect(img)
    if faces is None:
        return []
    return [[int(x), int(y), int(x + fw), int(y + fh)] for x, y, fw, fh in faces[:, :4]]


def mask_photo(src: str) -> tuple[str, list[dict]]:
    """반환: (가린 사진 경로, 찾은 항목 [{"kind": "번호"|"이름"|"얼굴", "text": 가린 글자, "box": [x1, y1, x2, y2]}, ...])
    가릴 게 없으면 원본 경로를 그대로 돌려준다."""
    if cv2 is None:
        return src, []
    img = cv2.imdecode(np.fromfile(src, np.uint8), cv2.IMREAD_COLOR)   # imread는 Windows 한글 경로를 못 읽음
    if img is None:                               # 읽을 수 없는 사진이면 손대지 않음
        return src, []

    words = reader().readtext(img)                # [(네 꼭짓점, 글자, 확신도), ...]
    is_doc = any(w in text.upper() for _, text, _ in words for w in DOC_WORDS)
    is_passport = any("PASSPORT" in text.upper() or "여권" in text for _, text, _ in words)
    found = []
    for corners, text, _ in words:
        kind = kind_of(text, is_doc, is_passport)
        if kind:
            xs, ys = [int(p[0]) for p in corners], [int(p[1]) for p in corners]
            found.append({"kind": kind, "text": text[:1] + "*" * (len(text) - 1),   # 기록에도 원문은 안 남김
                          "box": [min(xs), min(ys), max(xs), max(ys)]})
    found += [{"kind": "얼굴", "text": "", "box": box} for box in find_faces(img)]
    if not found:
        return src, []

    for f in found:
        x1, y1, x2, y2 = f["box"]
        cv2.rectangle(img, (x1, y1), (x2, y2), (0, 0, 0), thickness=-1)   # 흐리게 말고 검게 칠함 (복원 불가)
    out = str(Path(src).with_name(Path(src).stem + "_masked.jpg"))
    cv2.imencode(".jpg", img)[1].tofile(out)      # imwrite도 한글 경로에 조용히 실패함
    return out, found
