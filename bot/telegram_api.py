"""Minimal Telegram Bot API client on urllib (no aiogram / python-telegram-bot needed).

Only the methods this bot uses. Local product photos are uploaded once with
multipart/form-data; Telegram returns a file_id that is reused for later sends.
"""

from __future__ import annotations

import http.client
import html
import json
import logging
import mimetypes
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    def __init__(self, method: str, description: str, code: int | None = None, retry_after: int | None = None):
        super().__init__(f"{method}: {description}")
        self.code = code
        self.retry_after = retry_after


class BotAPI:
    def __init__(self, token: str, timeout: float = 40.0, opener: Callable = urllib.request.urlopen):
        if not token:
            raise ValueError("BOT_TOKEN is empty")
        self._base = f"https://api.telegram.org/bot{token}/"
        self.timeout = timeout
        self._open = opener
        self._file_ids: dict[str, str] = {}
        self.max_inline_wait = 3

    # -- transport ---------------------------------------------------------------------
    def call(self, method: str, **params: Any) -> Any:
        payload = {k: v for k, v in params.items() if v is not None}
        req = urllib.request.Request(
            self._base + method,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        return self._send(method, req)

    def _send(self, method: str, req: urllib.request.Request, attempt: int = 0) -> Any:
        try:
            with self._open(req, timeout=self.timeout) as resp:
                raw, status = resp.read(), getattr(resp, "status", 200)
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            raise TelegramError(method, f"network error: {type(exc).__name__}") from exc
        try:
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
        except ValueError:
            # 502/504 from a gateway come back as HTML.
            raise TelegramError(method, f"non-JSON response, HTTP {status}", status) from None
        if data.get("ok"):
            return data["result"]
        retry = (data.get("parameters") or {}).get("retry_after")
        if retry and int(retry) <= self.max_inline_wait and attempt == 0:
            # Short flood waits are absorbed here; longer ones go to the caller, so one chat
            # cannot freeze the whole polling loop.
            time.sleep(int(retry))
            return self._send(method, req, attempt + 1)
        # The token is part of the URL, so it never appears in this message.
        code = data.get("error_code") or (status if status >= 400 else None)
        raise TelegramError(method, data.get("description", f"HTTP {status}"), code, retry)

    def _multipart(self, method: str, fields: dict[str, Any], file_field: str, path: Path) -> Any:
        boundary = uuid.uuid4().hex
        body = bytearray()
        for name, value in fields.items():
            if value is None:
                continue
            if not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        body += (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode()
        body += path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            self._base + method, data=bytes(body), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
        return self._send(method, req)

    # -- methods -----------------------------------------------------------------------
    def get_updates(self, offset: int | None, timeout: int = 30) -> list[dict]:
        return self.call("getUpdates", offset=offset, timeout=timeout, allowed_updates=["message", "callback_query"])

    def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None) -> dict:
        try:
            return self._send_message(chat_id, text, reply_markup, "HTML")
        except TelegramError as exc:
            if exc.code != 400 or "parse" not in str(exc).lower():
                raise
            # Broken markup must not cost the customer the answer: resend as plain text.
            log.warning("HTML rejected by Telegram, resending as plain text")
            plain = html.unescape(re.sub(r"<[^>]+>", "", text))
            return self._send_message(chat_id, plain, reply_markup, None)

    def _send_message(self, chat_id: int, text: str, reply_markup: dict | None, parse_mode: str | None) -> dict:
        return self.call(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
            link_preview_options={"is_disabled": True},
        )

    def send_photo(self, chat_id: int, photo: str, caption: str, reply_markup: dict | None = None) -> dict:
        """`photo` is a URL, a file_id, or a local file path (uploaded once, then cached)."""
        key, path = photo, Path(photo)
        if key in self._file_ids:
            photo = self._file_ids[key]
        elif path.is_file():
            msg = self._multipart(
                "sendPhoto",
                {"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML", "reply_markup": reply_markup},
                "photo",
                path,
            )
            self._file_ids[key] = msg["photo"][-1]["file_id"]
            return msg
        return self.call("sendPhoto", chat_id=chat_id, photo=photo, caption=caption, parse_mode="HTML", reply_markup=reply_markup)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> Any:
        return self.call("answerCallbackQuery", callback_query_id=callback_query_id, text=text)
