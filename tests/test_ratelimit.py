from bot.ratelimit import RateLimiter
from conftest import USER, msg


def test_burst_then_block_then_refill():
    t = [0.0]
    rl = RateLimiter(burst=3, per_minute=6, clock=lambda: t[0])
    assert [rl.allow(1) for _ in range(4)] == [True, True, True, False]
    t[0] += 10  # 6/min -> one token per 10 s
    assert rl.allow(1) is True
    assert rl.allow(1) is False


def test_users_are_limited_separately():
    rl = RateLimiter(burst=1, per_minute=1, clock=lambda: 0.0)
    assert rl.allow(1) and rl.allow(2)
    assert not rl.allow(1)


def test_warning_is_sent_once_per_window():
    t = [0.0]
    rl = RateLimiter(clock=lambda: t[0])
    assert rl.should_warn(1) is True
    assert rl.should_warn(1) is False
    t[0] += 31
    assert rl.should_warn(1) is True


def test_dispatcher_drops_flood(make_bot):
    d, api, clock = make_bot(burst=3, per_minute=6)
    for _ in range(10):
        d.handle(msg("Скільки коштує доставка?"))
    texts = api.texts(USER["id"])
    answers = [t for t in texts if "80 ₴" in t]
    warnings = [t for t in texts if "дуже швидко" in t]
    assert len(answers) == 3 and len(warnings) == 1
    clock.t += 10
    d.handle(msg("Скільки коштує доставка?"))
    assert "80 ₴" in api.texts(USER["id"])[-1]
