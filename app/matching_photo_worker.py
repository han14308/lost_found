"""matching 디렉터리에서 실행되는 입출력 어댑터. 분석 로직은 원본을 호출한다."""
import base64
import json
import sys


def main():
    from app.search import photo_search_conditions

    request = json.load(sys.stdin)
    result = photo_search_conditions(
        base64.b64decode(request["photo"], validate=True), request.get("item_name"))
    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(type(exc).__name__, file=sys.stderr)
        raise SystemExit(1) from None
