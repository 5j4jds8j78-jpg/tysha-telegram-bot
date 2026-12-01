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
        return FakeResp(json.dumps({"content": [{"type": "text", "text": "Відповідь"}], "usage": {}}).encode())

    out = ClaudeClient("sk-test", "claude-haiku-5-5", opener=opener).complete("sys", [{"role": "user", "content": "q"}])
    assert out == "Відповідь"
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk-test"
    assert seen["headers"]["anthropic-version"] == "2023-06-01"
    assert seen["body"]["model"] == "claude-haiku-5-5" and seen["body"]["system"] == "sys"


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
