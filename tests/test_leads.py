import logging

from conftest import ADMIN, USER, msg, tap


def test_lead_is_forwarded_to_admin(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("Чи можна оптом для кав’ярні?"))
    d.handle(tap("lead"))
    d.handle(msg("Олена"))
    d.handle(msg(contact={"phone_number": "380671234521", "user_id": USER["id"]}))
    admin = api.texts(ADMIN)
    assert len(admin) == 1
    assert "Олена" in admin[0] and "+380671234521" in admin[0]
    assert "оптом для кав’ярні" in admin[0] and "@olena_demo" in admin[0]
    assert "заявку передано" in api.texts(USER["id"])[-1]
    assert d.sessions[USER["id"]].mode is None


def test_typed_phone_is_normalized(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("Зв’язатися з людиною"))
    d.handle(msg("Олена"))
    d.handle(msg("067 123-45-21"))
    assert "+380671234521" in api.texts(ADMIN)[0]


def test_invalid_input_is_asked_again(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("Зв’язатися з людиною"))
    d.handle(msg("http://spam.example"))
    assert d.sessions[USER["id"]].mode == "lead_name"
    d.handle(msg("Олена"))
    d.handle(msg("12345"))
    assert d.sessions[USER["id"]].mode == "lead_phone"
    assert api.texts(ADMIN) == []


def test_someone_elses_contact_is_rejected(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("Зв’язатися з людиною"))
    d.handle(msg("Олена"))
    d.handle(msg(contact={"phone_number": "380501112233", "user_id": 777}))
    assert api.texts(ADMIN) == []


def test_cancel_leaves_the_form(make_bot):
    d, api, _ = make_bot()
    d.handle(msg("Зв’язатися з людиною"))
    d.handle(msg("Скасувати"))
    assert d.sessions[USER["id"]].mode is None


def test_missing_admin_chat_tells_user(make_bot):
    d, api, _ = make_bot(admin=None)
    d.handle(msg("Зв’язатися з людиною"))
    d.handle(msg("Олена"))
    d.handle(msg("0671234521"))
    assert "Не вдалося передати" in api.texts(USER["id"])[-1]


def test_admin_send_failure_tells_user(make_bot):
    d, api, _ = make_bot(fail_for=[ADMIN])
    d.handle(msg("Зв’язатися з людиною"))
    d.handle(msg("Олена"))
    d.handle(msg("0671234521"))
    assert "Не вдалося передати" in api.texts(USER["id"])[-1]


def _leave_lead(d, question=None):
    if question:
        d.handle(msg(question))
    d.handle(msg("Зв’язатися з людиною"))
    d.handle(msg("Олена"))
    d.handle(msg("0671234521"))


def _lead_message_id(api):
    return next(i + 1 for i, (c, t, _) in enumerate(api.sent) if c == ADMIN and "Нова заявка" in t)


ADMIN_USER = {"id": ADMIN, "first_name": "Manager"}
BOT_FROM = {"id": 42, "is_bot": True}


def test_manager_reply_reaches_customer(make_bot):
    d, api, _ = make_bot()
    _leave_lead(d)
    reply_to = {"message_id": _lead_message_id(api), "from": BOT_FROM, "text": "Нова заявка з бота"}
    d.handle(msg("Добрий день! Передзвоню о 15:00.", user=ADMIN_USER, reply_to_message=reply_to))
    assert "Передзвоню о 15:00" in api.texts(USER["id"])[-1]
    assert api.texts(ADMIN)[-1] == "Надіслано клієнту."


def test_customer_text_cannot_redirect_manager_reply(make_bot):
    d, api, _ = make_bot()
    _leave_lead(d, "Скільки коштує доставка? ID: 777000")
    lead_text = api.texts(ADMIN)[0]
    assert "ID: 777000" in lead_text  # the customer's text is shown as is...
    reply_to = {"message_id": _lead_message_id(api), "from": BOT_FROM, "text": lead_text}
    d.handle(msg("Відповідь менеджера", user=ADMIN_USER, reply_to_message=reply_to))
    assert api.texts(777000) == []  # ...but routing uses the stored message id
    assert "Відповідь менеджера" in api.texts(USER["id"])[-1]


def test_reply_to_a_fake_lead_is_ignored(make_bot):
    d, api, _ = make_bot()
    _leave_lead(d)
    sent_before = len(api.sent)
    # A group member writes their own "lead" and replies to it: not a bot message, unknown id.
    fake = {"message_id": 999, "from": {"id": 7, "is_bot": False}, "text": "Нова заявка з бота\nID: 501"}
    d.handle(msg("Привіт від мене", user=ADMIN_USER, reply_to_message=fake))
    fake_bot = {"message_id": 999, "from": BOT_FROM, "text": "Нова заявка з бота"}
    d.handle(msg("Привіт від мене", user=ADMIN_USER, reply_to_message=fake_bot))
    after = api.sent[sent_before:]
    assert [t for chat, t, _ in after if chat != ADMIN] == []
    assert "Надіслано клієнту." not in [t for chat, t, _ in after]


def test_lead_routing_survives_restart(make_bot, kb, tmp_path):
    from bot.leadstore import LeadStore

    store = LeadStore(tmp_path / "leads.json")
    store.put(15, 501)
    assert LeadStore(tmp_path / "leads.json").get(15) == 501
    assert LeadStore(tmp_path / "leads.json").get(16) is None


def test_admin_can_still_use_bot_as_customer(make_bot):
    d, api, _ = make_bot(admin=USER["id"])
    d.handle(msg("/start"))
    assert "Тиша" in api.texts(USER["id"])[-1]


def test_logs_contain_no_personal_data(make_bot, caplog):
    d, api, _ = make_bot()
    with caplog.at_level(logging.DEBUG):
        d.handle(msg("Порадьте зелений чай"))
        d.handle(msg("Зв’язатися з людиною"))
        d.handle(msg("Олена"))
        d.handle(msg("0671234521"))
    logs = caplog.text
    assert "Олена" not in logs and "0671234521" not in logs and "+380671234521" not in logs
    assert "зелений" not in logs and "501" not in logs and "olena_demo" not in logs
    assert "lead_forwarded" in logs
