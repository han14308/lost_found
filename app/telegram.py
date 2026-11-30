"""터널 없이 실행하는 텔레그램 DM 접수봇: python -m app.telegram"""
import argparse
import logging
import os
import re
import time

import httpx

from app import telegram_store as store  # 공통 저장소가 .env를 먼저 읽는다.
from agents.lost_intake import button, handle_message, reply
from app.intake_photos import PhotoError, attach_photo, download_photo, MAX_PHOTO
from app.intake_search import search_turn

logger = logging.getLogger(__name__)
COMMANDS = {"/start": "분실물 접수", "/new": "새 접수", "/cancel": "접수 취소",
            "/status": "결과 확인", "/help": "도움말"}
BUTTONS = {"start": "분실물 접수", "new": "새 접수", "cancel": "접수 취소",
           "edit": "수정하기", "status": "결과 확인", "search": "습득물 검색"}
HELP = "물품명, 분실 날짜, 장소, 색상을 알려주세요. 사진은 접수 전에 1장 첨부할 수 있습니다(10MB 이하). 다시 보내면 교체됩니다.\n/start 접수 시작·이어하기\n/new 새 접수\n/cancel 작성 취소\n/status 마지막 결과\n접수 확정은 요약 아래 ‘접수하기’ 버튼을 눌러주세요."
WELCOME = "분실물 접수봇입니다. 보내주신 분실 상황에서 필요한 정보를 정리하고, 부족한 내용만 추가로 확인하겠습니다."


class TelegramError(Exception):
    def __init__(self, code, retry_after=3):
        self.code = code
        self.retry_after = retry_after
        # 원본 응답·요청 URL에는 토큰이나 사용자 입력이 포함될 수 있다.
        super().__init__(f"Telegram API 오류 ({code})")


class TelegramAPI:
    def __init__(self, token):
        self.client = httpx.Client(base_url=f"https://api.telegram.org/bot{token}/", timeout=40)
        self.file_base = f"https://api.telegram.org/file/bot{token}/"

    def photo(self, file_id):
        info = self.call("getFile", file_id=file_id)
        if info.get("file_size", 0) > MAX_PHOTO:
            raise PhotoError("사진은 10MB 이하로 보내주세요.")
        path = info.get("file_path", "")
        if not re.fullmatch(r"[A-Za-z0-9_/-]+\.[A-Za-z0-9]+", path) or path.startswith("/") or ".." in path:
            raise PhotoError("사진 경로를 확인하지 못했습니다. 다시 보내주세요.")
        return download_photo(self.client, self.file_base + path)

    def close(self):
        self.client.close()

    def call(self, method, **payload):
        response = self.client.post(method, json=payload)
        try:
            body = response.json()
        except ValueError:
            raise TelegramError(response.status_code) from None
        if not isinstance(body, dict) or not body.get("ok"):
            code = body.get("error_code", response.status_code) if isinstance(body, dict) else response.status_code
            delay = body.get("parameters", {}).get("retry_after", 3) if isinstance(body, dict) else 3
            raise TelegramError(code, delay)
        return body["result"]

    def send(self, chat_id, answer):
        # 4096자 한도에 여유를 두고, emoji의 UTF-16 길이도 넘지 않게 분리한다.
        text = answer["text"]
        chunks = [text[i:i + 2000] for i in range(0, len(text), 2000)]
        keyboard = []
        for item in answer.get("buttons", []):
            if item["label"] == "접수하기":
                data = "confirm:" + item["extra"]["confirm_token"]
            else:
                data = next(key for key, label in BUTTONS.items() if label == item["label"])
            keyboard.append([{"text": item["label"], "callback_data": data}])
        for index, chunk in enumerate(chunks):
            payload = {"chat_id": chat_id, "text": chunk}
            if index == len(chunks) - 1 and keyboard:
                payload["reply_markup"] = {"inline_keyboard": keyboard}
            self.call("sendMessage", **payload)


def parse_update(update):
    callback = update.get("callback_query")
    message = callback.get("message", {}) if callback else update.get("message", {})
    user = (callback or message).get("from", {})
    chat = message.get("chat", {})
    # 그룹/채널에서는 분실 장소나 본인확인 특징을 수집·응답하지 않는다.
    if chat.get("type") != "private" or user.get("is_bot") or user.get("id") != chat.get("id"):
        return None
    extra = {}
    photo_id = None
    if callback:
        data = callback.get("data", "")
        if re.fullmatch(r"confirm:[0-9a-f]{32}", data):
            text, extra = "접수하기", {"confirm_token": data.split(":", 1)[1]}
        else:
            text = BUTTONS.get(data)
            if text is None:
                return None
    else:
        photos = message.get("photo") or []
        if photos:
            photo_id = max(photos, key=lambda p: p.get("width", 0) * p.get("height", 0))["file_id"]
        elif message.get("document", {}).get("mime_type", "").startswith("image/"):
            photo_id = message["document"]["file_id"]
        text = (message.get("caption", "") if photo_id else message.get("text", "")).strip()
        if text.startswith("/"):
            command = text.split()[0].split("@")[0].lower()
            text = COMMANDS.get(command, "도움말")
    return {"chat_id": chat["id"], "user_id": str(user["id"]), "message": text, "extra": extra, "photo_id": photo_id}


def process_update(api, bot_id, update):
    callback = update.get("callback_query")
    if callback:
        try:
            api.call("answerCallbackQuery", callback_query_id=callback["id"])
        except (TelegramError, httpx.HTTPError):
            pass  # 오래된 버튼의 알림 만료와 접수 토큰 검증은 별개다.
    incoming = parse_update(update)
    if incoming is None:
        return
    update_id, user_id = update["update_id"], incoming["user_id"]
    answer = store.previous_reply(bot_id, update_id)
    if answer is None:
        saved = store.session(bot_id, user_id) or {}
        message = incoming["message"]
        turn = None
        if incoming["photo_id"] and len(message) <= 2000:
            try:
                state = saved.get("state") or {}
                if state.get("stage") == "submitted":
                    turn = handle_message(state, "분실물 접수", {})
                else:
                    turn = attach_photo(state, api.photo(incoming["photo_id"]), message, handler=handle_message)
                answer = turn.answer
            except Exception as error:
                logger.warning("사진 접수 실패: %s", type(error).__name__)
                answer = reply(str(error) if isinstance(error, PhotoError) else
                               "사진 처리에 실패했습니다. 이전 입력은 유지됩니다. 다시 보내주세요.")
        elif not message:
            answer = reply("텍스트 또는 사진으로 보내주세요. 사진은 10MB 이하의 JPG, PNG, WEBP, GIF를 지원합니다.")
        elif len(message) > 2000:
            answer = reply("한 번에 2,000자 이내로 보내주세요. 이전 입력은 유지됩니다.")
        elif message == "습득물 검색":
            turn = search_turn(saved.get("state") or {}, bot_id=bot_id, user_id=user_id)
            answer = turn.answer
        elif message == "도움말":
            answer = reply(HELP, button("분실물 접수"))
        elif message == "결과 확인":
            answer = saved.get("last_reply") or reply("분실한 물건을 말씀해주세요.", button("분실물 접수"))
        else:
            if message != "분실물 접수":
                try:
                    api.call("sendChatAction", chat_id=incoming["chat_id"], action="typing")
                except (TelegramError, httpx.HTTPError):
                    pass
            try:
                turn = handle_message(saved.get("state"), message, incoming["extra"])
                # /start 직후 사용자가 상황을 보내면 초기 질문이 늦게 도착해
                # 이미 알려준 물품을 다시 묻는 것처럼 보인다. 빈 접수의 시작은 안내만 한다.
                if (message == "분실물 접수" and not turn.state["fields"]
                        and turn.state["asked_field"] == "item_name"):
                    turn.answer = reply(WELCOME, button("접수 취소"))
                answer = turn.answer
            except Exception as error:
                logger.warning("접수 처리 실패: %s", type(error).__name__)
                answer = reply("처리 중 문제가 생겼습니다. 이전 입력은 유지됩니다. 같은 내용을 다시 보내주세요.")
        answer = store.save(bot_id, update_id, user_id, answer, turn)
    api.send(incoming["chat_id"], answer)


def poll_once(api, bot_id):
    updates = api.call("getUpdates", offset=store.offset(bot_id), timeout=25,
                       allowed_updates=["message", "callback_query"])
    for update in updates:
        try:
            process_update(api, bot_id, update)
        except TelegramError as error:
            if error.code != 403:
                raise
            # 사용자가 봇을 차단했더라도 다른 사용자의 대화는 계속 처리한다.
            logger.info("차단된 채팅의 응답을 건너뜁니다.")
        store.advance(bot_id, update["update_id"] + 1)


def run(check=False):
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
        raise RuntimeError(".env의 TELEGRAM_BOT_TOKEN에 @BotFather에서 발급받은 토큰을 넣어주세요.")
    api = TelegramAPI(token)
    try:
        me = api.call("getMe")
        if api.call("getWebhookInfo").get("url"):
            raise RuntimeError("이 봇에는 웹훅이 설정돼 있습니다. 기존 연결을 해제한 후 폴링을 실행하세요.")
        store.initialize()
        bot_id = f"telegram:{me['id']}"
        with store.bot_lock(bot_id):
            print(f"텔레그램 봇 연결 확인: https://t.me/{me['username']}", flush=True)
            if check:
                print("토큰·DB·폴링 설정 정상", flush=True)
                return
            print("DM 접수 대기 중. 종료: Ctrl+C", flush=True)
            while True:
                try:
                    poll_once(api, bot_id)
                except TelegramError as error:
                    if error.code in {401, 404, 409}:
                        raise
                    logger.warning("텔레그램 통신 재시도: %s", error.code)
                    time.sleep(min(max(error.retry_after, 1), 60))
                except Exception as error:
                    logger.warning("처리 재시도: %s", type(error).__name__)
                    time.sleep(3)
    finally:
        api.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="토큰·DB·웹훅 상태만 확인")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    # HTTP 로그에 봇 토큰을 포함한 URL이 기록되지 않게 한다.
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    try:
        run(check=args.check)
    except KeyboardInterrupt:
        print("\n텔레그램 봇을 종료했습니다.")
    except RuntimeError as error:
        print(str(error))
        raise SystemExit(1) from None
    except Exception as error:
        print(f"시작 또는 실행 실패: {type(error).__name__}. 토큰, 네트워크, DB와 중복 실행 여부를 확인하세요.")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
