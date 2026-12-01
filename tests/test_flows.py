import io
import json
import urllib.error

import pytest

from bot.orders import DemoOrders, WooCommerceOrders
from bot.quiz import recommend
from conftest import USER, msg, tap


def test_start_shows_menu(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("/start"))
    chat, text, markup = api.sent[-1]
    labels = [b["text"] for row in markup["keyboard"] for b in row]
    assert labels == ["Каталог", "Доставка й оплата", "Підібрати чай", "Статус замовлення", "Зв’язатися з людиною"]


def test_catalog_category_sends_cards(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("Каталог"))
    d.handle(tap("cat:teaware"))
    assert len(api.photos) == 4
    _, photo, caption, markup = api.photos[0]
    assert photo.endswith("p-teapot-dusk.jpg") and "1150 ₴" in caption
    assert markup["inline_keyboard"][0][0]["url"].endswith("/product/teapot-dusk-600/")


def test_quiz_flow(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("Підібрати чай"))
    d.handle(msg("щось інше"))  # not an option -> asked again
    assert d.sessions[USER["id"]].data["step"] == 0
    for answer in ("Увечері, без кофеїну", "Свіжий, трав'янистий", "У чайнику, без поспіху"):
        d.handle(msg(answer))
    assert "Лучні трави" in api.texts(USER["id"])[-1]
    assert api.photos[-1][1].endswith("p-meadow-blend.jpg")


@pytest.mark.parametrize(
    "time,taste,brew,expected",
    [
        ("day", ("rich",), "quick", "black-tea-bergamot"),
        ("day", ("fresh",), "ritual", "sencha-rankova-rosa"),
        ("day", ("fresh",), "unusual", "matcha-ceremonial"),
        ("day", ("floral", "berry"), "unusual", "flowering-jasmine-star"),
        ("evening", ("floral", "berry"), "quick", "chamomile-whole-flowers"),
        ("evening", ("rich",), "unusual", "dried-rosehip"),
    ],
)
def test_quiz_mapping(kb, time, taste, brew, expected):
    rec = recommend(kb, {"time": (time,), "taste": taste, "brew": (brew,)})
    assert rec.main.slug == expected
    if time == "evening":
        assert not rec.main.caffeine and (rec.alternative is None or not rec.alternative.caffeine)


def test_order_status_requires_matching_phone(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("Статус замовлення"))
    d.handle(msg("1043"))
    d.handle(msg("1111"))
    assert "Не знайшов" in api.texts(USER["id"])[-1]
    d.handle(msg("1043"))
    d.handle(msg("0937"))
    assert "відправлено" in api.texts(USER["id"])[-1] and "20450123456789" in api.texts(USER["id"])[-1]


def test_order_attempts_are_limited(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("де моє замовлення?"))
    for _ in range(3):
        d.handle(msg("1042"))
        d.handle(msg("0000"))
    assert d.sessions[USER["id"]].mode is None
    assert "Менеджер перевірить" in api.texts(USER["id"])[-1]


def test_demo_orders():
    o = DemoOrders()
    assert o.find("№1042", "4521").status == "processing"
    assert o.find("1042", "0000") is None
    assert o.find("9999", "4521") is None


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_woocommerce_orders_checks_phone():
    seen = {}

    def opener(req, timeout):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        body = {"number": "77", "status": "processing", "total": "620.00", "billing": {"phone": "+38 (067) 123-45-21"}}
        return FakeResp(json.dumps(body).encode())

    wc = WooCommerceOrders("https://shop.example", "ck_x", "cs_y", opener=opener)
    info = wc.find("77", "4521")
    assert info.status == "processing" and info.total == 620
    assert seen["url"] == "https://shop.example/wp-json/wc/v3/orders/77"
    assert seen["auth"].startswith("Basic ")
    assert wc.find("77", "9999") is None


def test_woocommerce_404_is_not_found():
    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(b"{}"))

    assert WooCommerceOrders("https://s.example", "k", "s", opener=opener).find("1", "1234") is None


def test_woocommerce_requires_https():
    with pytest.raises(ValueError):
        WooCommerceOrders("http://s.example", "k", "s")


def test_order_lockout_survives_new_conversations(make_bot):
    d, api, clock = make_bot()
    for _ in range(2):  # 2 conversations x 3 misses
        d.handle(msg("Статус замовлення"))
        for _ in range(3):
            d.handle(msg("1043"))
            d.handle(msg("0000"))
    d.handle(msg("Статус замовлення"))
    assert "Забагато невдалих спроб" in api.texts(USER["id"])[-1]
    assert d.sessions[USER["id"]].mode is None
    clock.t += 3601
    d.handle(msg("Статус замовлення"))
    d.handle(msg("1043"))
    d.handle(msg("0937"))
    assert "відправлено" in api.texts(USER["id"])[-1]


def test_callback_without_message_is_answered_and_ignored(make_bot):
    d, api, _ = make_bot()
    answered = []
    api.answer_callback_query = lambda cid, text=None: answered.append(cid)
    d.handle({"update_id": 1, "callback_query": {"id": "x", "from": USER, "data": "cat:teaware"}})
    d.handle({"update_id": 2, "callback_query": {"id": "y", "from": USER, "data": "cat:teaware",
                                                 "message": {"chat": {"id": -100, "type": "group"}}}})
    assert answered == ["x", "y"] and api.photos == []


def test_message_without_sender_is_ignored(make_bot):
    d, api, _ = make_bot()
    d.handle({"update_id": 3, "message": {"message_id": 1, "chat": {"id": 1, "type": "private"}, "text": "hi"}})
    assert api.sent == []
