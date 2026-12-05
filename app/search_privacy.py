"""Production search text policy, adapted from the final classification evaluation."""
import re
import unicodedata

from matching.app import embeddings

PROTECTED = re.compile(
    r"성명|이름|성함|명의|소유자|분실자\s*[:=]|담당자\s*[:=]|[가-힣]{2,5}(?:님|씨)(?![가-힣])|"
    r"연락처|전화번호|주민.{0,3}번호|카드\s*번호|계좌|비밀번호|비번|본인\s*확인|일련\s*번호|시리얼|"
    r"내용물|잠금\s*화면|스티커\s*문구|각인\s*문구|"
    r"\b(?:pin|password|cvc|cvv|imei|serial)\b|https?://|@|"
    r"(?<!\d)(?:\d[ .()/‐–-]*){5,}(?!\d)|[가-힣0-9]+(?:로|길|동)\s+\d+|"
    r"\d{2,3}\s*[가-힣]\s*\d{4}|[가-힣][*○]{1,3}[가-힣○*]?", re.I,
)
CLAUSES = re.compile(r"[\n;；,，]+|(?<=[.!?])\s+")
PRODUCT_VERSION = re.compile(r"(?<=\S) 프로 [0-9]{1,2}(?=\s|$)")
DERIVED_VERIFY = re.compile(r"흠집의?\s*위치|스티커\s*(?:글자|내용)|각인|잠금|내용물|패턴\s*잠금")


def safe_name(value):
    text = embeddings.normalize(value)
    # Keep product names such as “에어팟 프로 2” when checking address patterns.
    checked = PRODUCT_VERSION.sub(" 프로", text)
    if PROTECTED.search(checked) or DERIVED_VERIFY.search(checked):
        return ""
    return text if embeddings.search_notes(checked) else ""


def approved_notes(value):
    text = unicodedata.normalize("NFKC", value)
    text = "".join(c for c in text if unicodedata.category(c) not in {"Cf", "Cc"} or c == "\n")
    clauses = (clause.strip() for clause in CLAUSES.split(text) if clause.strip())
    safe = " ".join(clause for clause in clauses
                    if not PROTECTED.search(clause) and not DERIVED_VERIFY.search(clause)
                    and embeddings.search_notes(clause))
    return "" if embeddings.label_key(safe) in embeddings.UNKNOWN_VALUES else safe
