from bot.main import Backoff, connect, poll
from bot.telegram_api import TelegramError


class FakeApi:
    def __init__(self, script):
        self.script = list(script)

    def get_updates(self, offset, timeout=30):
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def call(self, method, **kw):
        return self.get_updates(None)


class FakeDispatcher:
    def __init__(self):
        self.seen = []

    def handle(self, update):
        self.seen.append(update["update_id"])
        if update["update_id"] == 2:
            raise KeyError("boom")

    def cleanup(self):
        pass


def test_backoff_grows_and_caps():
    b = Backoff(cap=8)
    assert [b.next() for _ in range(6)] == [1, 2, 4, 8, 8, 8]
    b.reset()
    assert b.next() == 1


def test_poll_survives_gateway_errors_and_bad_updates():
    sleeps = []
    api = FakeApi([
        TelegramError("getUpdates", "non-JSON response, HTTP 502", 502),
        ValueError("weird"),
        [{"update_id": 1}, {"update_id": 2}, {"update_id": 3}],
        TelegramError("getUpdates", "Too Many Requests", 429, retry_after=20),
    ])
    d = FakeDispatcher()
    assert poll(api, d, sleep=sleeps.append, max_cycles=4) == 0
    assert d.seen == [1, 2, 3]
    assert sleeps == [1, 2, 20]


def test_poll_stops_on_revoked_token():
    api = FakeApi([TelegramError("getUpdates", "Unauthorized", 401)])
    assert poll(api, FakeDispatcher(), sleep=lambda s: None, max_cycles=5) == 1


def test_connect_retries_then_stops_on_401():
    sleeps = []
    api = FakeApi([TelegramError("getMe", "network error", None), {"username": "b"}])
    assert connect(api, sleep=sleeps.append) == {"username": "b"} and sleeps == [1]
    assert connect(FakeApi([TelegramError("getMe", "Unauthorized", 401)]), sleep=sleeps.append) is None
