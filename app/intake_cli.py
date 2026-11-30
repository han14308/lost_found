"""자연어로 분실 상황을 입력하고 누락된 필수 항목을 보충한다."""
from pathlib import Path

from dotenv import load_dotenv
from openai import APIError

from agents.lost_intake import ask_missing, ask_notes, extract_information, new_state, validate_schema
from agents.lost_schema import LostReport, format_location


def collect_report():
    state = new_state()
    prompt = "잃어버린 물건과 기억나는 상황을 자유롭게 말씀해 주세요."
    while True:
        print(prompt)
        message = input("> ").strip()
        if not message:
            continue
        state["message"] = message
        try:
            changes = extract_information(state)
        except APIError as exc:
            print(f"모델 호출에 실패했습니다 ({type(exc).__name__}). 기존 답변은 유지됩니다.")
            continue
        state.update(changes)
        state.update(validate_schema(state))
        if not (state["missing_fields"] or state["invalid_fields"]):
            if state.get("notes_checked"):
                return LostReport.model_validate(state["fields"])
            state.update(ask_notes(state))
        else:
            state.update(ask_missing(state))
        prompt = state["answer"]["text"]


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    try:
        report = collect_report()
    except (EOFError, KeyboardInterrupt):
        print("\n입력을 종료했습니다.")
        return

    print("\n필수 항목 입력 완료")
    for name, value in report.model_dump(exclude_none=True).items():
        title = LostReport.model_fields[name].title
        if name == "location":
            value = format_location(value)
        print(f"{title}: {'입력됨' if name == 'private_features' else value}")


if __name__ == "__main__":
    main()
