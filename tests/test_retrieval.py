from bot.knowledge import stem, tokens


def ids(hits):
    return [h.item.slug if h.kind == "product" else h.item.id for h in hits]


def test_delivery_question_finds_delivery_faq(kb):
    assert ids(kb.search("Скільки коштує доставка?"))[0] == "delivery_price"


def test_payment_question(kb):
    assert ids(kb.search("Чи можна оплатити карткою?"))[0] == "payment"


def test_word_forms_match(kb):
    # "зеленого" and "зелений" share a stem, so the inflected form still finds green teas
    assert stem("зеленого") == stem("зелений")
    top = ids(kb.search("хочу зеленого чаю", limit=3))
    assert set(top) <= {"sencha-rankova-rosa", "matcha-ceremonial", "flowering-jasmine-star"}


def test_product_by_name_and_synonym(kb):
    assert ids(kb.search("бергамот"))[0] == "black-tea-bergamot"
    assert ids(kb.search("матча для латте"))[0] == "matcha-ceremonial"
    assert ids(kb.search("кюсю"))[0] == "kyusu-snow-300"


def test_no_caffeine_excludes_caffeinated(kb):
    hits = kb.search("щось без кофеїну на вечір", limit=10)
    assert hits
    assert all(h.kind != "product" or not h.item.caffeine for h in hits)


def test_price_cap(kb):
    hits = [h for h in kb.search("чай до 200 грн", limit=10) if h.kind == "product"]
    assert hits and all(h.item.price <= 200 for h in hits)


def test_numbers_are_not_keywords(kb):
    assert "200" not in tokens("шипшина 200 г")


def test_offtopic_has_no_strong_hits(kb):
    hits = kb.search("яка погода в Києві завтра")
    assert not hits or hits[0].score < 2.5


def test_allowed_prices_cover_catalog_and_delivery(kb):
    allowed = kb.allowed_prices()
    assert {220, 400, 460, 520, 1150, 80, 1200} <= allowed
    assert 50 not in allowed
