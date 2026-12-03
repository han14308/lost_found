"""에이전트 노드. 노드는 State를 받아 바꿀 값만 돌려준다."""
import base64
import mimetypes
import os
from pathlib import Path
from typing import Literal

from dotenv import find_dotenv, load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from agents.categories import (ALWAYS_PRIVATE, ALWAYS_VERIFY, CATEGORIES, COLORS, MODEL_CATEGORIES, MULTI_RULE,
                               SUB_HINTS,
                               NAME_EXAMPLES, color_label, handover_for, notice_text, template_for)
from agents.state import handoff
from mcp_server.client import call_tool, mask, mask_name
from ocr.mask import mask_photo

load_dotenv(find_dotenv())
MODEL = os.getenv("MCP_LAB_MODEL", "gpt-6-luna")
REASONING = {"reasoning_effort": "none"} if MODEL.startswith("gpt-6") else {}
llm = ChatOpenAI(model=MODEL, temperature=0, timeout=60, **REASONING)

UNKNOWN = "확인 불가"


# ---- 사진 판독 (VLM): 같은 모델·같은 API 키에 이미지를 함께 보낸다 ----
VLM_PROMPT = ("습득물 사진 판독 담당입니다. 사진에 실제로 보이는 것만 짧은 문장으로 적으세요.\n"
              "첫 줄은 '종류: 대분류 > 소분류 (실제 물품 이름)' 한 줄로, 아래 분류 목록에서 가장 가까운 것을 고르세요. "
              "모양이 애매하면 후보 2개까지 쓰세요. 그다음 색상(물품 본체 색, 케이스·포장 비닐·배경 제외), 브랜드·로고, "
              "재질·형태, 크기 짐작, 흠집·스티커·글자 같은 특이점을 적으세요.\n"
              "보이지 않는 것은 짐작하지 마세요. 사람 이름·카드번호 같은 글자가 보이면 '식별 정보 있음'이라고만 쓰세요.\n"
              "종류가 휴대폰·태블릿·노트북·이어폰·스마트워치로 확실할 때만 카메라 배치·로고·버튼으로 제조사와 모델명을 특정하세요. "
              "형식: '모델 추정: 제조사 모델명 (근거: ...)'. 종류가 확실하지 않으면 모델을 추정하지 마세요.\n"
              f"{MULTI_RULE}\n분류 목록: {CATEGORIES}\n헷갈리는 분류의 뜻: {SUB_HINTS}")


def describe_photo(photo_path: str | None) -> tuple[str, str | None]:
    """사진 속 개인정보를 가린 뒤, 가린 사진으로 특징을 판독한다. 반환: (판독 글, 가린 사진 경로)
    사진이 밖(OpenAI)으로 나가는 유일한 곳이라 가리기를 여기서 한다 → 어디서 불러도 가리기가 빠지지 않음."""
    if not photo_path:
        return "", None
    try:
        masked, _ = mask_photo(photo_path)        # 가릴 게 없으면 원본 경로를 그대로 돌려줌
    except Exception as e:                        # 가리기에 실패하면 원본을 보내지도, 보여 주지도 않음
        return f"(사진 가리기 실패로 판독하지 않음: {type(e).__name__})", None
    mime = mimetypes.guess_type(masked)[0] or "image/jpeg"
    data = base64.b64encode(Path(masked).read_bytes()).decode()
    try:
        r = llm.invoke([SystemMessage(VLM_PROMPT), HumanMessage(content=[
            {"type": "text", "text": "이 습득물 사진을 판독하세요."},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}},
        ])])
        return r.text, masked
    except Exception as e:                        # 판독 실패로 등록 전체가 실패하지 않게
        return f"(사진 판독 실패: {type(e).__name__})", masked


def source_text(state) -> str:
    """에이전트에게 주는 근거 자료: 신고서 + 담당자 메모·체크 사항 + 사진 판독."""
    r = state["report"]
    chosen = " > ".join(x for x in [r.get("category_main"), r.get("category_sub")] if x) or "(선택 안 함)"
    return (f"습득일: {r['date']}\n습득장소: {r['place']}\n담당자가 고른 분류: {chosen}\n"
            f"담당자 특징 메모: {r.get('memo') or '(없음)'}\n"
            f"담당자 체크 사항: {', '.join(r.get('checks', [])) or '(없음)'}\n"
            f"사진 판독: {state.get('photo_desc') or '(없음)'}\n"
            f"담당자 수정 요청(메모보다 우선): {state.get('feedback') or '(없음)'}")   # 검증도 이걸 근거로 봐야 루프가 안 돎


# ---- ① Registration Agent: 정보 최대 확보 ----
class Feature(BaseModel):
    name: str = Field(description="템플릿 항목 이름")
    value: str = Field(description=f"근거가 있는 값을 짧게(단어 위주, 20자 안쪽). 다른 항목과 겹치는 말은 쓰지 않음. 근거가 없으면 '{UNKNOWN}'")



class Extract(BaseModel):
    category: Literal[tuple(CATEGORIES)] = Field(description="대분류")
    sub_category: str = Field(description="대분류에 속한 소분류. 모르면 빈 문자열")
    item_name: str = Field(description=f"'[브랜드·모델] [종류]' 모양의 짧은 물품명. 색상은 넣지 않음. 예: {NAME_EXAMPLES}")
    color: Literal[tuple(COLORS)] = Field(description="물품의 대표 색 하나. 목록에서만 고름")
    features: list[Feature]
    low_value: bool = Field(description="재산적 가치가 거의 없고 주인이 찾으러 올 가능성이 낮은 물품이면 true")
    low_value_reason: str = Field(description="low_value가 true일 때 왜 가치가 없다고 봤는지 사진·메모 근거로 한 문장. 아니면 빈 문자열")
    low_value_action: str = Field(description="low_value가 true일 때 담당자에게 권하는 처리 한 문장 "
                                              "(예: 내용물이 없으면 폐기, 내용물 확인 후 내용물 기준으로 다시 등록). 아니면 빈 문자열")


REG_PROMPT = ("습득물 등록 담당입니다. 아래 자료에 적힌 내용만 근거로 물품 분류와 특징을 뽑으세요. "
              "담당자가 고른 분류가 있으면 그대로 쓰고, 담당자 수정 요청이 있으면 메모보다 우선하세요. "
              f"분류별 템플릿 항목을 모두 채우고, 근거가 없는 항목은 '{UNKNOWN}'로 쓰세요. 지어내지 마세요.\n"
              f"{sorted(MODEL_CATEGORIES)}는 사진 판독의 '모델 추정'을 모델명에 쓰고, 물품명도 '제조사 모델명 종류'로 쓰세요 "
              "(예: 애플 에어팟 맥스 헤드폰). 색·재질만으로 이름 짓지 마세요.\n"
              f"{MULTI_RULE} 분류·물품명·색상 모두 그 물품 기준입니다.\n"
              "소분류 '기타'는 목록의 다른 소분류가 하나도 맞지 않을 때만 고르세요. "
              "대분류 '기타물품'도 다른 대분류에 맞는 것이 없을 때만 고르세요. 사진 판독의 '종류'를 우선 따르세요.\n"
              f"헷갈리는 분류의 뜻: {SUB_HINTS}\n"
              "주인이 일부러 찾으러 오지 않을 만큼 가치가 없는 물품은 low_value로 표시하고 이유와 권장 처리를 쓰세요. "
              "예: 매장 포장 봉투·종이 쇼핑백·판촉 주머니, 일회용 컵·빨대·용기, 영수증·전단·티켓 잔여물, 빈 상자·빈 병, "
              "비닐우산·나무젓가락 같은 일회용품, 먹다 남은 음식. 목록에 없어도 같은 이유면 판단하세요. "
              "단, 따로 돈 주고 사는 물품(브랜드 가방·에코백·텀블러), 내용물이 있다는 근거, 이름·사진 등 개인적 의미가 있어 보이면 "
              "low_value가 아닙니다. 애매하면 false로 두세요.\n"
              f"분류(대분류: 소분류): {CATEGORIES}\n"
              f"템플릿: { {c: template_for(c) for c in CATEGORIES} }")
reg_llm = llm.with_structured_output(Extract, method="function_calling")


def registration(state):
    if "photo_desc" not in state:                 # 사진은 처음 한 번만 가리고 판독 (재추출·수정 요청 때 다시 부르지 않음)
        desc, masked = describe_photo(state.get("photo_path"))
        state = {**state, "photo_desc": desc, "photo_path": masked}   # 이후로는 가린 사진만 씀
    prompt = REG_PROMPT
    if state.get("problems"):                     # 검증에서 돌아온 경우
        prompt += "\n이전 추출의 문제: " + "; ".join(state["problems"])
    r = reg_llm.invoke([SystemMessage(prompt), HumanMessage(source_text(state))])

    report = state["report"]
    category = report.get("category_main") or r.category          # 담당자 선택이 우선
    sub = report.get("category_sub") or r.sub_category
    if sub not in CATEGORIES[category]:                             # 목록에 없는 소분류 → 그 대분류의 마지막('기타' 계열)
        sub = CATEGORIES[category][-1]
    got = {f.name: f.value for f in r.features}
    features = {k: got.get(k) or UNKNOWN for k in template_for(category)}   # 템플릿 항목은 코드로 보장
    item = {"category": category, "sub_category": sub, "item_name": r.item_name, "color": r.color, "features": features,
            "low_value_reason": (r.low_value_reason.strip() or "재산적 가치가 낮은 물품으로 보입니다.") if r.low_value else "",
            "low_value_action": (r.low_value_action.strip() or "내용물이 없으면 폐기를 검토하세요.") if r.low_value else ""}
    return {"item": item, "photo_desc": state["photo_desc"], "photo_path": state.get("photo_path"),
            "handoffs": [handoff("registration_agent", "verification_agent", "추출 결과 검증")]}


# ---- ② Verification Agent: 정확성 + 담당자가 확인할 점 ----
class Check(BaseModel):
    ok: bool = Field(description="모든 값이 자료로 뒷받침되면 true")
    problems: list[str] = Field(description="자료에 없는데 적힌 값, 분류 오류 등. 없으면 빈 목록")
    to_check: list[str] = Field(description="담당자가 실물을 보고 확인하면 공고가 좋아질 점 (최대 3개). "
                                            "예: 메모에 브랜드가 없음, 내용물 확인 필요")


VER_PROMPT = (f"습득물 검증 담당입니다. 추출 결과의 각 값이 자료에 근거가 있는지 확인하세요. "
              f"'{UNKNOWN}'은 문제가 아닙니다. 자료에 없는 값을 지어냈거나 분류가 틀렸으면 problems에 적으세요. "
              "사진 판독의 '모델 추정'과 그로부터 정한 제조사·모델명·물품명은 근거가 있는 값으로 인정하고(problems 아님), "
              "대신 to_check에 실물 확인을 요청하세요. 담당자가 분류를 고르지 않은 것도 문제가 아닙니다. "
              f"'{UNKNOWN}'으로 남은 중요한 항목은 담당자가 확인할 점(to_check)으로 적으세요.")
ver_llm = llm.with_structured_output(Check, method="function_calling")


def verification(state):
    c = ver_llm.invoke([SystemMessage(VER_PROMPT),
                        HumanMessage(f"[자료]\n{source_text(state)}\n\n[추출 결과]\n{state['item']}")])
    to_check = c.to_check
    if state["item"]["features"].get("모델명") == UNKNOWN:      # 전자기기 모델명은 매칭 핵심이라 코드로 확인 요청
        to_check = ["모델명 확인 (기기 뒷면 표기, 설정 화면, 각인 등)"] + to_check
    if c.ok:
        return {"problems": [], "to_check": to_check,
                "handoffs": [handoff("verification_agent", "privacy_agent", "공개 범위 판단")]}
    return {"problems": c.problems, "to_check": to_check, "tries": state.get("tries", 0) + 1}


# ---- ③ Privacy Agent: 노출 최소화 ----
class Level(BaseModel):
    name: str = Field(description="항목 이름만, 값은 빼고 (예: 색상)")
    level: Literal["공개", "본인확인용", "비공개"]


class Disclosure(BaseModel):
    levels: list[Level]


PRIV_PROMPT = ("습득물 공고의 공개 범위 담당입니다. 각 특징을 분류하세요.\n"
               "- 공개: 분실자가 검색·매칭에 쓰는 일반 특징 (색상, 브랜드, 형태, 기종)\n"
               "- 본인확인용: 주인만 알 만한 세부 (내용물, 잠금화면, 스티커 문구, 흠집 위치) — 공고에 올리지 않고 수령 때 질문으로 씀\n"
               "- 비공개: 사람을 식별하는 정보 (이름, 카드·전화·증명서 번호)")
priv_llm = llm.with_structured_output(Disclosure, method="function_calling")


class Question(BaseModel):
    question: str = Field(description="분실자에게 물을 질문. 답을 질문에 드러내지 않음 (예: '헤드밴드 안쪽은 어떤 소재인가요?')")
    answer: str = Field(description="본인확인용 특징에서 가져온 맞는 답")


class Questions(BaseModel):
    questions: list[Question] = Field(description="최대 2개")


Q_PROMPT = ("습득물 수령 창구 담당입니다. 아래 '본인확인용 특징'만 써서, 물건을 찾으러 온 사람에게 물을 질문을 최대 2개 만드세요. "
            "공고에 공개된 내용(물품명·색상·공개 특징)으로는 맞힐 수 없어야 하고, 질문에 답이 드러나면 안 됩니다.")
q_llm = llm.with_structured_output(Questions, method="function_calling")


def privacy(state):
    features = {k: v for k, v in state["item"]["features"].items() if v != UNKNOWN}
    d = priv_llm.invoke([SystemMessage(PRIV_PROMPT), HumanMessage(str(features))])
    level = {x.name: x.level for x in d.levels}
    draft = build_draft(state["report"], state["item"], features, level)
    if draft["verify"]:                           # 본인확인용 특징이 있어야 질문을 만들 수 있음
        q = q_llm.invoke([SystemMessage(Q_PROMPT), HumanMessage(
            f"공개된 내용: {draft['notice']['item_name']}, {draft['notice']['color']}, {draft['public']}\n"
            f"본인확인용 특징: {draft['verify']}")])
        draft["handover"]["questions"] = [x.model_dump() for x in q.questions[:2]]
    return {"draft": draft, "handoffs": [handoff("privacy_agent", "approval", "담당자 검토")]}


def build_draft(report, item, features, level):
    """판단(모델 또는 담당자) 위에 코드 규칙을 덮어쓴다: 식별 항목은 무조건 비공개, 값은 가리기, 습득자명은 넣지 않음."""
    draft = {"public": {}, "verify": {}, "private": []}
    for name, value in features.items():
        lv = "비공개" if name in ALWAYS_PRIVATE else level.get(name, "본인확인용")   # 판단 누락은 안전한 쪽으로
        if name in ALWAYS_VERIFY and lv == "공개":     # 주인만 알 세부는 공개 금지 (모델·담당자 판단보다 우선)
            lv = "본인확인용"
        if lv == "공개":
            draft["public"][name] = mask(value)
        elif lv == "본인확인용":
            draft["verify"][name] = mask(value)  # 자유 서술 안에 섞인 번호도 저장 전에 가림
        else:
            draft["private"].append(name)
    name = mask(item["item_name"])
    color = color_label(item.get("color")) or color_label(features.get("색상")) or ""
    org = report.get("org") or "접수기관"
    draft["notice"] = {"category": item["category"], "sub_category": item.get("sub_category", ""),
                       "item_name": name, "color": color, "date": report["date"], "place": report["place"],
                       "org": org, "tel": report.get("tel", ""), "features": draft["public"],
                       "photo": report.get("photo_url", ""),
                       "owner": mask_name(features.get("명의자", "")) or "-",   # 분실자명: 처음·끝 글자만 (명의자 원문은 비공개)
                       "content": notice_text(org, report["date"], name, color, draft["public"])}   # 문장은 코드가 틀에 끼워 만듦
    draft["handover"] = {"methods": handover_for(item["category"]), "questions": []}   # 수령 시 본인 확인 (질문은 privacy가 채움)
    draft["notice"]["prepare"] = draft["handover"]["methods"]   # 공고에는 확인 방법만 (질문·답은 공개하지 않음)
    return draft


# ---- ④ 담당자 결정: 승인 / 수정후승인 / 수정요청 / 폐기 ----
MAX_REVISE = 2                                    # 담당자 수정 요청으로 다시 도는 상한 (초안 값)


def approval(state):
    r = state["report"]
    d = interrupt({"draft": state["draft"], "problems": state.get("problems", []),
                   "to_check": state.get("to_check", []), "revisions": state.get("revisions", 0),
                   "photo_desc": state.get("photo_desc", ""), "memo": r.get("memo", ""), "checks": r.get("checks", [])})
    act = d["action"]

    if act == "승인":
        return publish(state["draft"])

    if act == "수정후승인":                        # 담당자가 고친 값 → 모델 없이 코드 규칙만 적용
        features = {**d.get("public", {}), **d.get("verify", {})}
        level = {k: "공개" for k in d.get("public", {})} | {k: "본인확인용" for k in d.get("verify", {})}
        item = {**state["item"], "item_name": d.get("item_name") or state["item"]["item_name"],
                "color": d.get("color") if d.get("color") in COLORS else state["item"].get("color")}
        draft = build_draft(state["report"], item, features, level)
        draft["handover"]["questions"] = state["draft"].get("handover", {}).get("questions", [])   # 모델 없이 → 앞서 만든 질문 유지
        draft["notice"]["owner"] = state["draft"]["notice"].get("owner", "-")   # 명의자는 담당자 입력에 없으니 앞서 가린 값 유지
        return publish(draft)

    if act == "수정요청":                          # 담당자 코멘트를 들고 처음(추출)부터 다시
        if state.get("revisions", 0) >= MAX_REVISE:
            return {"status": "revise_limit",
                    "problems": [f"수정 요청이 {MAX_REVISE}회를 넘었습니다. 직접 고쳐 승인하거나 폐기해 주세요."]}
        feedback = "\n".join(x for x in [state.get("feedback"), d.get("comment", "")] if x)   # 이전 요청도 유지
        return {"status": "revising", "feedback": feedback, "revisions": state.get("revisions", 0) + 1,
                "tries": 0, "problems": [],
                "handoffs": [handoff("approval", "registration_agent", "담당자 수정 요청: " + d.get("comment", ""))]}

    return {"status": "discarded"}


def publish(draft):
    """데이터를 바꾸는 Tool은 approval만 호출한다 (허용 목록)."""
    result = call_tool("approval", "publish_notice", {"notice": draft["notice"],   # 공고에는 공개 정보만
                                                        "verify_features": {"features": draft["verify"], "handover": draft["handover"]}})
    if not result["ok"]:
        raise RuntimeError(result["text"])
    return {"draft": draft, "status": "published", "notice_id": result["data"]["notice_id"]}
