from __future__ import annotations

from typing import Protocol


class TelegramClient(Protocol):
    def send(self, text: str) -> None: ...


# ---------------------------------------------------------------------------
# 실제 구현: Telegram Bot API sendMessage
# ---------------------------------------------------------------------------

import logging  # noqa: E402
from typing import Any  # noqa: E402

from pipeline.clients._retry import api_retry, check_response  # noqa: E402

logger = logging.getLogger(__name__)

TELEGRAM_BASE_URL = "https://api.telegram.org"
MAX_MESSAGE_CHARS = 4096


def split_message(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """limit 이하 조각으로 나눈다. 가능하면 줄바꿈에서, 안 되면 글자 수로 자른다."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = ""
        current += line
    if current:
        chunks.append(current)
    return chunks


class TelegramBotClient:
    """TelegramClient의 실제 구현. 봇 토큰이 URL 경로에 들어가므로 오류 메시지에서 가린다.
    리포트 본문은 서식 파싱 없이(plain text) 보내 특수문자 때문에 실패하지 않게 한다."""

    def __init__(self, bot_token: str, chat_id: str, session: Any = None, base_url: str = TELEGRAM_BASE_URL):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self._token = bot_token
        self.chat_id = chat_id
        self.base_url = base_url.rstrip("/")

    @api_retry
    def _call(self, method: str, payload: dict) -> dict:
        try:
            response = self._session.post(f"{self.base_url}/bot{self._token}/{method}", json=payload, timeout=30)
        except Exception as exc:  # 연결 오류 메시지에도 URL(토큰)이 들어갈 수 있어 가린다
            raise ConnectionError(str(exc).replace(self._token, "***")) from None
        return check_response(response, redact=(self._token,)).json()

    def send(self, text: str) -> None:
        for chunk in split_message(text):
            self._call("sendMessage", {"chat_id": self.chat_id, "text": chunk, "disable_web_page_preview": True})

    def me(self) -> dict:
        return self._call("getMe", {})["result"]


def _selftest() -> str:
    from pipeline.clients.selftest import require_env

    env = require_env("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
    client = TelegramBotClient(env["TELEGRAM_BOT_TOKEN"], env["TELEGRAM_CHAT_ID"])
    bot = client.me()
    client.send("First Day Guide selftest: 텔레그램 연결 확인 메시지입니다.")
    return f"봇 @{bot.get('username')} → 테스트 메시지 1건 전송"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("telegram", _selftest)
