import io
import json
import urllib.error

import pytest

from bot.config import Settings, load_dotenv
from bot.llm import ClaudeClient, LLMError
from bot.telegram_api import BotAPI, TelegramError


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_claude_request_shape():
    seen = {}

    def opener(req, timeout):
        seen["headers"] = {k.lower(): v for k, v in req.header_items()}
        seen["body"] = json.loads(req.data)
        seen["url"] = req.full_url
        return FakeResp(json.dumps({"content": [{"type": "text", "text": "Відповідь"}], "stop_reason": "end_turn", "usage": {}}).encode())

    out = ClaudeClient("sk-test", "claude-haiku-5-5", opener=opener).complete("sys", [{"role": "user", "content": "q"}])
    assert out == "Відповідь"
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk-test"
    assert seen["headers"]["anthropic-version"] == "2023-06-01"
    assert seen["body"]["model"] == "claude-haiku-5-5" and seen["body"]["system"] == "sys"
    # Haiku 5.5: no sampling parameters, thinking off explicitly, room for the answer
    assert not {"temperature", "top_p", "top_k"} & seen["body"].keys()
    assert seen["body"]["thinking"] == {"type": "disabled"}
    assert seen["body"]["max_tokens"] >= 1024


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
def test_claude_truncated_or_refused_is_llm_error(stop):
    def opener(req, timeout):
        return FakeResp(json.dumps({"content": [{"type": "text", "text": "Обірван"}], "stop_reason": stop}).encode())

    with pytest.raises(LLMError, match=stop):
        ClaudeClient("k", "m", opener=opener).complete("s", [])


def test_claude_http_error_is_llm_error():
    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "unauthorized", {}, io.BytesIO(b'{"error":"invalid x-api-key"}'))

    with pytest.raises(LLMError, match="401"):
        ClaudeClient("bad", "m", opener=opener).complete("s", [])


def test_telegram_call_and_error_without_token():
    def ok(req, timeout):
        assert json.loads(req.data) == {"chat_id": 1, "text": "hi", "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
        return FakeResp(b'{"ok": true, "result": {"message_id": 5}}')

    assert BotAPI("123:SECRET", opener=ok).send_message(1, "hi")["message_id"] == 5

    def bad(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "f", {}, io.BytesIO(b'{"ok":false,"error_code":403,"description":"Forbidden: bot was blocked by the user"}'))

    with pytest.raises(TelegramError) as exc:
        BotAPI("123:SECRET", opener=bad).send_message(1, "hi")
    assert "SECRET" not in str(exc.value) and exc.value.code == 403


def test_settings_from_env_file(tmp_path, monkeypatch):
    for k in ("BOT_TOKEN", "ANTHROPIC_API_KEY", "ADMIN_CHAT_ID", "CLAUDE_MODEL"):
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text('BOT_TOKEN="1:abc"\n# comment\nADMIN_CHAT_ID=-100123\nANTHROPIC_API_KEY=\n', encoding="utf-8")
    s = Settings.from_env(env)
    assert s.bot_token == "1:abc" and s.admin_chat_id == -100123
    assert not s.ai_enabled and s.claude_model == "claude-haiku-5-5"


def test_real_env_wins_over_file(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "from-env")
    env = tmp_path / ".env"
    env.write_text("BOT_TOKEN=from-file\n", encoding="utf-8")
    load_dotenv(env)
    import os

    assert os.environ["BOT_TOKEN"] == "from-env"


def test_local_photo_is_uploaded_once_then_reused(tmp_path):
    img = tmp_path / "p.jpg"
    img.write_bytes(b"\xff\xd8fakejpeg")
    calls = []

    def opener(req, timeout):
        calls.append(req)
        return FakeResp(b'{"ok": true, "result": {"photo": [{"file_id": "small"}, {"file_id": "BIG"}]}}')

    api = BotAPI("1:x", opener=opener)
    api.send_photo(1, str(img), "<b>Чай</b>", {"inline_keyboard": []})
    assert calls[0].get_header("Content-type").startswith("multipart/form-data")
    assert b"fakejpeg" in calls[0].data and "Чай".encode() in calls[0].data
    api.send_photo(2, str(img), "again")
    assert json.loads(calls[1].data)["photo"] == "BIG"


def test_gateway_html_error_is_telegram_error():
    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, io.BytesIO(b"<html>502 Bad Gateway</html>"))

    with pytest.raises(TelegramError) as exc:
        BotAPI("1:x", opener=opener).get_updates(None)
    assert exc.value.code == 502


def test_network_error_is_telegram_error():
    import http.client

    def opener(req, timeout):
        raise http.client.IncompleteRead(b"")

    with pytest.raises(TelegramError):
        BotAPI("1:x", opener=opener).get_updates(None)


def test_long_flood_wait_is_not_slept_inline(monkeypatch):
    slept = []
    monkeypatch.setattr("bot.telegram_api.time.sleep", slept.append)

    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 429, "x", {}, io.BytesIO(
            b'{"ok":false,"error_code":429,"description":"Too Many Requests","parameters":{"retry_after":40}}'))

    with pytest.raises(TelegramError) as exc:
        BotAPI("1:x", opener=opener).send_message(1, "hi")
    assert exc.value.retry_after == 40 and slept == []


def test_short_flood_wait_is_retried(monkeypatch):
    slept = []
    monkeypatch.setattr("bot.telegram_api.time.sleep", slept.append)
    replies = iter([
        b'{"ok":false,"error_code":429,"description":"Too Many Requests","parameters":{"retry_after":2}}',
        b'{"ok":true,"result":{"message_id":9}}',
    ])

    def opener(req, timeout):
        return FakeResp(next(replies))

    assert BotAPI("1:x", opener=opener).send_message(1, "hi")["message_id"] == 9
    assert slept == [2]


def test_bad_html_is_resent_as_plain_text():
    bodies = []

    def opener(req, timeout):
        body = json.loads(req.data)
        bodies.append(body)
        if body.get("parse_mode") == "HTML":
            raise urllib.error.HTTPError(req.full_url, 400, "x", {}, io.BytesIO(
                b'{"ok":false,"error_code":400,"description":"Bad Request: can\'t parse entities"}'))
        return FakeResp(b'{"ok":true,"result":{"message_id":1}}')

    BotAPI("1:x", opener=opener).send_message(1, "<b>Чай</b> &amp; посуд")
    assert bodies[-1]["text"] == "Чай & посуд" and "parse_mode" not in bodies[-1]


def test_bad_int_in_env_is_clear_error(tmp_path, monkeypatch):
    from bot.config import ConfigError

    monkeypatch.setenv("ADMIN_CHAT_ID", "my-chat")
    with pytest.raises(ConfigError, match="ADMIN_CHAT_ID"):
        Settings.from_env(None)
