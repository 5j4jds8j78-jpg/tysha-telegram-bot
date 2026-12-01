import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.assistant import Assistant  # noqa: E402
from bot.config import Settings  # noqa: E402
from bot.handlers import Dispatcher  # noqa: E402
from bot.knowledge import KnowledgeBase  # noqa: E402
from bot.orders import DemoOrders  # noqa: E402

ADMIN = 900
USER = {"id": 501, "first_name": "Олена", "username": "olena_demo"}


class Recorder:
    def __init__(self, fail_for=()):
        self.sent = []  # (chat_id, text, markup)
        self.photos = []
        self.fail_for = set(fail_for)

    def send_message(self, chat_id, text, reply_markup=None):
        if chat_id in self.fail_for:
            raise OSError("network down")
        self.sent.append((chat_id, text, reply_markup))
        return {"message_id": len(self.sent)}

    def send_photo(self, chat_id, photo, caption, reply_markup=None):
        self.photos.append((chat_id, photo, caption, reply_markup))
        return {"message_id": 1}

    def answer_callback_query(self, callback_query_id, text=None):
        return True

    def texts(self, chat_id):
        return [t for c, t, _ in self.sent if c == chat_id]


class FakeLLM:
    def __init__(self, reply="", error=None):
        self.reply = reply
        self.error = error
        self.calls = []

    def complete(self, system, messages, max_tokens=600):
        self.calls.append((system, messages))
        if self.error:
            raise self.error
        return self.reply


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture(scope="session")
def kb():
    return KnowledgeBase.load()


@pytest.fixture
def make_bot(kb):
    def factory(admin=ADMIN, llm=None, fail_for=(), burst=50, per_minute=600):
        settings = Settings(admin_chat_id=admin, rate_limit_burst=burst, rate_limit_per_minute=per_minute)
        api = Recorder(fail_for)
        clock = Clock()
        d = Dispatcher(settings, kb, api, Assistant(kb, llm), DemoOrders(), clock=clock)
        return d, api, clock

    return factory


_ids = iter(range(1, 10**6))


def msg(text=None, user=USER, chat_id=None, **extra):
    m = {"message_id": next(_ids), "chat": {"id": chat_id or user["id"], "type": "private"}, "from": user}
    if text is not None:
        m["text"] = text
    m.update(extra)
    return {"update_id": next(_ids), "message": m}


def tap(data, user=USER):
    return {
        "update_id": next(_ids),
        "callback_query": {"id": "cb", "from": user, "data": data, "message": {"chat": {"id": user["id"]}}},
    }
