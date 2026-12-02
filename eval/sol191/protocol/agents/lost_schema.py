"""접수 스키마. 필수 여부·형식·추가 질문을 여기에서 함께 정의한다."""
from copy import deepcopy
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, create_model, field_validator

from agents.categories import CATEGORIES, COLORS, color_label

UNKNOWN_ANSWERS = {"모름", "몰라요", "기억 안 나요", "없음", "없어요", "건너뛰기", "확인 불가"}
Category = Literal[tuple(CATEGORIES)]
Color = Literal[tuple(COLORS)]


class SubwayStation(BaseModel):
    station_id: str
    station_name: str
    lines: list[str]
    station_codes: dict[str, str]


class Location(BaseModel):
    query: str
    status: Literal["matched", "not_found", "unavailable"]
    stations: list[SubwayStation] = Field(default_factory=list)
    source: str


class LostReport(BaseModel):
    """확정할 신고의 기준. 기본값 없는 항목은 필수 응답, None 기본값은 선택이다."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    item_name: str = Field(min_length=1, max_length=100, title="물품",
        description="잃어버린 물건의 종류 또는 이름",
        json_schema_extra={"question": "어떤 물건을 잃어버리셨나요? 예: 지갑, 아이폰"})
    lost_date: date = Field(title="분실 날짜",
        description="분실 날짜 YYYY-MM-DD. 날짜를 알 수 없으면 추측하지 않고 null",
        json_schema_extra={"question": "언제 잃어버리셨나요? 분실 날짜를 알려주세요. 예: 2026-11-30"})
    place: str = Field(min_length=1, max_length=200, title="분실 장소",
        description="분실 장소, 마지막으로 본 곳 또는 이동 경로",
        json_schema_extra={"question": "어디에서 잃어버리셨나요? 마지막으로 본 장소나 이동 경로도 좋습니다. 모르면 '모름'이라고 해주세요."})
    color: Color = Field(title="색상",
        description="matching 표준 색상 코드. 검은색은 블랙(검정)색. 불분명하면 null",
        json_schema_extra={"question": "물건의 색상은 무엇인가요? 예: 검정, 흰색, 파랑, 빨강"})
    special_notes: str | None = Field(default=None, min_length=1, max_length=400, title="특이사항",
        description="사용자가 말한 추가 특징이나 특이사항. 없으면 없음",
        json_schema_extra={"question": "마지막으로 특이사항이 있나요? 예: 모서리가 닳았어요, 파란 키링이 달려 있어요. 없으면 '없음'이라고 해주세요. (400자 이내)"})
    public_features: str | None = Field(default=None, min_length=1, max_length=400, title="외관 특징",
        description="브랜드·모양·재질·크기 등 외관 특징. 개인 식별정보나 내용물은 제외",
        json_schema_extra={"question": "브랜드·모양·크기처럼 겉으로 구별할 특징이 있나요? 없으면 '없음'이라고 해주세요."})
    private_features: str | None = Field(default=None, min_length=1, max_length=400, title="본인확인용 특징",
        description="내용물·각인처럼 본인만 아는 비공개 특징",
        json_schema_extra={"question": "내용물·각인처럼 본인만 아는 특징이 있나요? 비공개로 저장합니다. 전체 카드번호·비밀번호는 쓰지 마세요. 없으면 '없음'이라고 해주세요."})
    category: Category | None = Field(default=None, title="분류", description="물품 대분류",
        json_schema_extra={"question": "물품 분류를 확인할 수 있도록 어떤 종류의 물건인지 다시 알려주세요."})
    sub_category: str | None = Field(default=None, title="소분류", description="대분류에 속하는 공식 소분류명. 불명확하면 null",
        json_schema_extra={"question": "물품의 세부 종류를 알려주세요. 모르면 '모름'이라고 해주세요."})
    brand: str | None = Field(default=None, min_length=1, max_length=100, title="브랜드",
        description="언급한 경우에만 브랜드 입력",
        json_schema_extra={"question": "브랜드를 다시 알려주세요. 모르면 '모름'이라고 해주세요."})
    location: Location | None = Field(default=None, title="역·노선 후보",
        description="MCP 조회로만 확장한 위치 정보. 실제 분실 노선 확정값이 아님",
        json_schema_extra={"derived": True})
    photo: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", title="사진",
        description="이전 접수의 사진 ID (신규 사진 접수 중단)", json_schema_extra={"derived": True})

    @field_validator("lost_date")
    @classmethod
    def past_or_today(cls, value):
        if value > datetime.now(ZoneInfo("Asia/Seoul")).date():
            raise ValueError("분실 날짜는 오늘(한국 시간)보다 미래일 수 없습니다.")
        return value

    @field_validator("item_name")
    @classmethod
    def require_item_type(cls, value):
        if value in UNKNOWN_ANSWERS or value == "미상":
            raise ValueError("물건의 종류는 필요합니다.")
        return value

    @field_validator("color", mode="before")
    @classmethod
    def normalize_color(cls, value):
        return (color_label(value) or value) if isinstance(value, str) else value

    @field_validator("sub_category")
    @classmethod
    def check_sub_category(cls, value, info: ValidationInfo):
        if value is not None and value not in CATEGORIES.get(info.data.get("category"), []):
            raise ValueError("대분류에 속하는 소분류를 입력하세요.")
        return value


def make_extraction_schema():
    """한 메시지에 모든 값이 없을 수 있으므로 추출용 모델은 전부 nullable로 만든다."""
    fields = {}
    for name, definition in LostReport.model_fields.items():
        if definition.json_schema_extra.get("derived"):
            continue
        field = deepcopy(definition)
        field.default = None
        field.json_schema_extra = None
        fields[name] = (definition.annotation | None, field)
    return create_model("ExtractedFields", __config__=LostReport.model_config, **fields)


ExtractedFields = make_extraction_schema()
QUESTIONS = {name: field.json_schema_extra["question"] for name, field in LostReport.model_fields.items()
             if "question" in field.json_schema_extra}


def normalize_legacy_fields(fields):
    """과거 접수를 현재 계약으로 읽는다. 원본·상대 날짜를 임의로 수정하지 않는다."""
    fields = dict(fields)
    if "lost_place" in fields:
        fields.setdefault("place", fields.pop("lost_place"))
    if "lost_at" in fields:
        old_date = fields.pop("lost_at")
        try:
            fields.setdefault("lost_date", date.fromisoformat(old_date[:10]).isoformat())
        except (ValueError, TypeError):
            pass
    return fields


def format_location(location):
    if location["status"] == "unavailable":
        return "역 정보 조회 불가 (입력한 장소는 유지됩니다)"
    if location["status"] == "not_found":
        return "공식 노선도에서 일치하는 역을 찾지 못했습니다"
    return "; ".join(f"{station['station_name']} ({', '.join(station['lines'])})"
                     for station in location["stations"])
