"""Update router: menu, catalog, quiz, lead form, order status, free-text questions.

Transport-agnostic: it receives raw Bot API update dicts and talks to anything with
send_message / send_photo / answer_callback_query. The real bot passes BotAPI, the
simulator and the tests pass a recorder, so every flow runs without Telegram.
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

from .assistant import Assistant, Reply
from .config import DATA_DIR, Settings
from .knowledge import KnowledgeBase, Product
from .leadstore import LeadStore
from .orders import OrderSource
from .quiz import QUESTIONS, option_traits, recommend
from .ratelimit import RateLimiter

log = logging.getLogger(__name__)

BTN_CATALOG = "Каталог"
BTN_DELIVERY = "Доставка й оплата"
BTN_QUIZ = "Підібрати чай"
BTN_ORDER = "Статус замовлення"
BTN_HUMAN = "Зв’язатися з людиною"
BTN_CANCEL = "Скасувати"
BTN_SHARE_PHONE = "Надіслати мій номер"

MAIN_MENU = {
    "keyboard": [
        [{"text": BTN_CATALOG}, {"text": BTN_DELIVERY}],
        [{"text": BTN_QUIZ}, {"text": BTN_ORDER}],
        [{"text": BTN_HUMAN}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
    "input_field_placeholder": "Запитайте про чай або доставку",
}
CANCEL_MENU = {"keyboard": [[{"text": BTN_CANCEL}]], "resize_keyboard": True, "one_time_keyboard": True}
PHONE_MENU = {
    "keyboard": [[{"text": BTN_SHARE_PHONE, "request_contact": True}], [{"text": BTN_CANCEL}]],
    "resize_keyboard": True,
    "one_time_keyboard": True,
}
HUMAN_BUTTON = {"inline_keyboard": [[{"text": BTN_HUMAN, "callback_data": "lead"}]]}

WELCOME = (
    "Вітаю! Я помічник чайної крамниці <b>«Тиша»</b>.\n\n"
    "Підкажу з вибором чаю, покажу ціни, розповім про доставку й оплату, перевірю статус замовлення. "
    "Можна просто написати питання своїми словами."
)
HELP = (
    "Що я вмію:\n"
    "• відповідати про товари, ціни, доставку й оплату;\n"
    "• підібрати чай за трьома питаннями;\n"
    "• перевірити статус замовлення;\n"
    "• передати ваш контакт менеджеру.\n\n"
    "/start — меню, /cancel — скасувати поточну дію."
)

ORDER_INTENT = re.compile(
    r"(статус|номер)\s+(мого\s+)?(замовлення|заказ)|де\s+(моє|мій|моя)\s+(замовлення|заказ|посилка)|\bттн\b|відстеж",
    re.I,
)
HUMAN_INTENT = re.compile(
    r"(покли\w*|з['’]?єдна\w*|зв['’]?яж\w*|хочу|потрібен|потрібна|дайте)\s+(з\s+|до\s+)?(менеджер\w*|оператор\w*|людин\w*)"
    r"|жив\w*\s+людин|з\s+людиною|передзвоніть|зателефонуйте мені",
    re.I,
)
MAX_ORDER_ATTEMPTS = 3  # per conversation, then a human is offered
ORDER_LOCKOUT_MISSES = 5  # per user per hour, survives /start and new conversations
ORDER_LOCKOUT_WINDOW = 3600.0
KYIV = ZoneInfo("Europe/Kyiv")


class Api(Protocol):
    def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None) -> dict: ...
    def send_photo(self, chat_id: int, photo: str, caption: str, reply_markup: dict | None = None) -> dict: ...
    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> object: ...


@dataclass
class Session:
    mode: str | None = None  # quiz | lead_name | lead_phone | order_number | order_phone
    data: dict = field(default_factory=dict)
    last_question: str | None = None
    touched: float = 0.0


def normalize_phone(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 10 and digits.startswith("0"):
        return "+38" + digits
    if len(digits) == 12 and digits.startswith("380"):
        return "+" + digits
    if raw.strip().startswith("+") and 10 <= len(digits) <= 15 and not digits.startswith("380"):
        return "+" + digits
    return None


def valid_name(raw: str) -> str | None:
    name = " ".join(raw.split())
    if not 2 <= len(name) <= 40 or re.search(r"\d|https?:|www\.|@|/", name) or not re.search(r"[^\W\d_]", name):
        return None
    return name


class Dispatcher:
    def __init__(
        self,
        settings: Settings,
        kb: KnowledgeBase,
        api: Api,
        assistant: Assistant,
        orders: OrderSource,
        limiter: RateLimiter | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(KYIV),
        leads: LeadStore | None = None,
    ):
        self.s = settings
        self.kb = kb
        self.api = api
        self.assistant = assistant
        self.orders = orders
        self.limiter = limiter or RateLimiter(settings.rate_limit_burst, settings.rate_limit_per_minute, clock)
        self.clock = clock
        self.now = now
        self.sessions: dict[int, Session] = {}
        self.leads = leads if leads is not None else LeadStore(None)
        self.order_misses: dict[int, list[float]] = {}

    # -- utils -------------------------------------------------------------------------
    def uid(self, user_id: int) -> str:
        """Pseudonymous id for logs: the same user is traceable across lines, but not identifiable."""
        return hashlib.sha256(f"{self.s.log_salt}:{user_id}".encode()).hexdigest()[:10]

    def session(self, chat_id: int) -> Session:
        s = self.sessions.setdefault(chat_id, Session())
        s.touched = self.clock()
        return s

    def cleanup(self, idle: float = 3600.0) -> None:
        """Forget idle sessions (state is in memory; see README for persistence)."""
        now = self.clock()
        for chat_id in [c for c, s in self.sessions.items() if now - s.touched > idle]:
            del self.sessions[chat_id]
        for chat_id in [c for c, ts in self.order_misses.items() if not ts or now - ts[-1] > ORDER_LOCKOUT_WINDOW]:
            del self.order_misses[chat_id]
        self.limiter.cleanup(idle)

    def product_url(self, p: Product) -> str:
        return f"{self.s.shop_url}/product/{p.slug}/"

    def send_card(self, chat_id: int, p: Product) -> None:
        attrs = " · ".join(v for k, v in p.attributes.items() if k in ("Вода", "Час", "Фасування", "Об’єм"))
        caption = f"<b>{html.escape(p.name)}</b>\n{html.escape(p.price_text())}\n\n{html.escape(p.short)}"
        if attrs:
            caption += f"\n<i>{html.escape(attrs)}</i>"
        markup = {"inline_keyboard": [[{"text": "Відкрити в магазині", "url": self.product_url(p)}]]}
        self.api.send_photo(chat_id, str(DATA_DIR / "images" / p.image), caption, markup)

    # -- entry point -------------------------------------------------------------------
    def handle(self, update: dict) -> None:
        if "callback_query" in update:
            cq = update["callback_query"]
            # Answer first, so the button spinner never hangs, whatever happens next.
            self.api.answer_callback_query(cq["id"])
            message = cq.get("message") or {}  # absent for inline-mode or very old messages
            chat = message.get("chat") or {}
            user = cq.get("from") or {}
            if "id" not in chat or "id" not in user or chat.get("type", "private") != "private":
                return
            if self._admit(chat["id"], user["id"]):
                self.on_callback(chat["id"], user, cq.get("data", ""))
            return

        msg = update.get("message")
        if not msg or "from" not in msg or "chat" not in msg:
            return
        chat_id = msg["chat"]["id"]
        if self.s.admin_chat_id is not None and chat_id == self.s.admin_chat_id and msg.get("reply_to_message"):
            # The owner often uses their own chat as ADMIN_CHAT_ID, so only replies are admin commands.
            if self.on_admin_message(msg):
                return
        if msg["chat"].get("type", "private") != "private":
            return
        if not self._admit(chat_id, msg["from"]["id"]):
            return
        self.on_message(chat_id, msg["from"], msg)

    def _admit(self, chat_id: int, user_id: int) -> bool:
        if self.limiter.allow(user_id):
            return True
        log.info("rate_limited user=%s", self.uid(user_id))
        if self.limiter.should_warn(user_id):
            self.api.send_message(chat_id, "Ви пишете дуже швидко. Зачекайте, будь ласка, хвилинку — і я відповім.")
        return False

    # -- messages ----------------------------------------------------------------------
    def on_message(self, chat_id: int, user: dict, msg: dict) -> None:
        sess = self.session(chat_id)
        text = (msg.get("text") or "").strip()
        contact = msg.get("contact")

        if text in ("/start", "/menu") or text.startswith("/start "):
            sess.mode, sess.data = None, {}
            log.info("start user=%s", self.uid(user["id"]))
            self.api.send_message(chat_id, WELCOME, MAIN_MENU)
            return
        if text == "/help":
            self.api.send_message(chat_id, HELP, MAIN_MENU)
            return
        if text in ("/cancel", BTN_CANCEL):
            sess.mode, sess.data = None, {}
            self.api.send_message(chat_id, "Скасовано. Чим ще допомогти?", MAIN_MENU)
            return

        if sess.mode == "quiz":
            return self.quiz_step(chat_id, sess, text)
        if sess.mode in ("lead_name", "lead_phone"):
            return self.lead_step(chat_id, user, sess, text, contact)
        if sess.mode in ("order_number", "order_phone"):
            return self.order_step(chat_id, sess, text)

        if text == BTN_CATALOG:
            return self.show_catalog(chat_id)
        if text == BTN_DELIVERY:
            log.info("intent=delivery user=%s", self.uid(user["id"]))
            return self.api.send_message(chat_id, self.kb.delivery_text(), HUMAN_BUTTON)
        if text == BTN_QUIZ:
            return self.start_quiz(chat_id, sess)
        if text == BTN_HUMAN or HUMAN_INTENT.search(text):
            return self.start_lead(chat_id, sess)
        if text == BTN_ORDER or ORDER_INTENT.search(text):
            return self.start_order(chat_id, sess)
        if not text:
            self.api.send_message(chat_id, "Поки що я розумію лише текст. Напишіть, будь ласка, питання словами.")
            return
        self.free_text(chat_id, user, sess, text)

    def free_text(self, chat_id: int, user: dict, sess: Session, text: str) -> None:
        reply: Reply = self.assistant.answer(text, sess.last_question)
        log.info("question user=%s source=%s cards=%d len=%d", self.uid(user["id"]), reply.source, len(reply.products), len(text))
        if reply.source != "smalltalk":
            sess.last_question = text[:500]
        self.api.send_message(chat_id, reply.text, HUMAN_BUTTON if reply.offer_human else None)
        for p in reply.products:
            self.send_card(chat_id, p)

    # -- callbacks ---------------------------------------------------------------------
    def on_callback(self, chat_id: int, user: dict, data: str) -> None:
        sess = self.session(chat_id)
        if data.startswith("cat:"):
            category = data[4:]
            products = self.kb.by_category(category)
            if not products:
                return
            log.info("intent=catalog category=%s user=%s", category, self.uid(user["id"]))
            self.api.send_message(chat_id, f"<b>{self.kb.categories[category]}</b> — {len(products)} шт.")
            for p in products:
                self.send_card(chat_id, p)
        elif data == "lead":
            self.start_lead(chat_id, sess)
        elif data == "quiz":
            self.start_quiz(chat_id, sess)

    def show_catalog(self, chat_id: int) -> None:
        rows = [[{"text": name, "callback_data": f"cat:{slug}"}] for slug, name in self.kb.categories.items()]
        self.api.send_message(chat_id, "Оберіть розділ:", {"inline_keyboard": rows})

    # -- quiz --------------------------------------------------------------------------
    def _ask(self, chat_id: int, step: int) -> None:
        q = QUESTIONS[step]
        keyboard = [[{"text": label}] for label, _ in q.options] + [[{"text": BTN_CANCEL}]]
        prefix = f"Питання {step + 1} з {len(QUESTIONS)}. "
        self.api.send_message(chat_id, prefix + q.text, {"keyboard": keyboard, "resize_keyboard": True, "one_time_keyboard": True})

    def start_quiz(self, chat_id: int, sess: Session) -> None:
        sess.mode, sess.data = "quiz", {"step": 0, "answers": {}}
        self._ask(chat_id, 0)

    def quiz_step(self, chat_id: int, sess: Session, text: str) -> None:
        step = sess.data["step"]
        traits = option_traits(step, text)
        if traits is None:
            self.api.send_message(chat_id, "Оберіть, будь ласка, один із варіантів на кнопках.")
            return self._ask(chat_id, step)
        sess.data["answers"][QUESTIONS[step].key] = traits
        if step + 1 < len(QUESTIONS):
            sess.data["step"] = step + 1
            return self._ask(chat_id, step + 1)
        rec = recommend(self.kb, sess.data["answers"])
        sess.mode, sess.data = None, {}
        log.info("quiz_done result=%s", rec.main.slug)
        self.api.send_message(chat_id, rec.text(), MAIN_MENU)
        self.send_card(chat_id, rec.main)

    # -- lead form (handoff to a human) -------------------------------------------------
    def start_lead(self, chat_id: int, sess: Session) -> None:
        sess.mode, sess.data = "lead_name", {}
        self.api.send_message(
            chat_id,
            "Передам ваше питання менеджеру. Як до вас звертатися?",
            CANCEL_MENU,
        )

    def lead_step(self, chat_id: int, user: dict, sess: Session, text: str, contact: dict | None) -> None:
        if sess.mode == "lead_name":
            name = valid_name(text)
            if not name:
                self.api.send_message(chat_id, "Напишіть, будь ласка, ім’я — без цифр і посилань.", CANCEL_MENU)
                return
            sess.data["name"] = name
            sess.mode = "lead_phone"
            self.api.send_message(
                chat_id,
                "Дякую! Ваш номер телефону? Можна просто натиснути кнопку нижче.\n"
                "<i>Номер побачить лише менеджер, щоб передзвонити вам.</i>",
                PHONE_MENU,
            )
            return

        raw_phone = contact.get("phone_number", "") if contact else text
        if contact and contact.get("user_id") not in (None, user["id"]):
            raw_phone = ""  # someone else's contact card
        phone = normalize_phone(raw_phone)
        if not phone:
            self.api.send_message(chat_id, "Не схоже на номер. Приклад: 067 123 45 67 або +380671234567.", PHONE_MENU)
            return
        lead = {"name": sess.data["name"], "phone": phone}
        question = sess.last_question
        sess.mode, sess.data = None, {}
        if self.forward_lead(chat_id, user, lead, question):
            log.info("lead_forwarded user=%s", self.uid(user["id"]))
            self.api.send_message(
                chat_id,
                "Готово, заявку передано. Менеджер зателефонує вам у робочий час "
                f"({self.kb.shop['manager_hours']}).",
                MAIN_MENU,
            )
        else:
            self.api.send_message(
                chat_id,
                "Не вдалося передати заявку — вибачте. Спробуйте, будь ласка, трохи пізніше.",
                MAIN_MENU,
            )

    def forward_lead(self, chat_id: int, user: dict, lead: dict, question: str | None) -> bool:
        if self.s.admin_chat_id is None:
            log.error("lead not forwarded: ADMIN_CHAT_ID is not set")
            return False
        username = f"@{user['username']}" if user.get("username") else "без username"
        text = (
            "<b>Нова заявка з бота</b>\n"
            f"Ім’я: {html.escape(lead['name'])}\n"
            f"Телефон: {lead['phone']}\n"
            f"Telegram: {html.escape(username)}\n"
            f"Питання: {html.escape(question) if question else 'не вказано'}\n"
            f"Час: {self.now().strftime('%d.%m.%Y %H:%M')}\n\n"
            "<i>Відповідь на це повідомлення (Reply) бот перешле клієнту.</i>"
        )
        try:
            sent = self.api.send_message(self.s.admin_chat_id, text)
            self.leads.put(sent["message_id"], chat_id)
            return True
        except Exception as exc:  # network / blocked bot / wrong chat id
            log.error("lead not forwarded: %s", type(exc).__name__)
            return False

    def on_admin_message(self, msg: dict) -> bool:
        """Manager replies to a lead message -> the text goes to that customer."""
        replied = msg.get("reply_to_message") or {}
        text = (msg.get("text") or "").strip()
        if not (replied.get("from") or {}).get("is_bot"):
            return False
        target = self.leads.get(replied.get("message_id"))
        if target is None or not text:
            return False
        try:
            self.api.send_message(target, f"<b>Менеджер «Тиші»:</b>\n{html.escape(text)}")
            self.api.send_message(self.s.admin_chat_id, "Надіслано клієнту.")
            log.info("admin_reply_sent user=%s", self.uid(target))
        except Exception as exc:
            self.api.send_message(self.s.admin_chat_id, "Не вдалося надіслати: клієнт міг зупинити бота.")
            log.warning("admin reply failed: %s", type(exc).__name__)
        return True

    # -- order status ------------------------------------------------------------------
    def _order_locked(self, chat_id: int) -> bool:
        now = self.clock()
        recent = [t for t in self.order_misses.get(chat_id, []) if now - t < ORDER_LOCKOUT_WINDOW]
        self.order_misses[chat_id] = recent
        return len(recent) >= ORDER_LOCKOUT_MISSES

    def start_order(self, chat_id: int, sess: Session) -> None:
        if self._order_locked(chat_id):
            self.api.send_message(chat_id, "Забагато невдалих спроб. Спробуйте через годину або зверніться до менеджера.", HUMAN_BUTTON)
            return
        sess.mode, sess.data = "order_number", {"attempts": 0}
        self.api.send_message(chat_id, "Напишіть номер замовлення — він є в листі чи SMS після оформлення.", CANCEL_MENU)

    def order_step(self, chat_id: int, sess: Session, text: str) -> None:
        if sess.mode == "order_number":
            number = re.sub(r"\D", "", text)
            if not 1 <= len(number) <= 10:
                self.api.send_message(chat_id, "Номер замовлення складається з цифр, наприклад 1042.", CANCEL_MENU)
                return
            sess.data["number"] = number
            sess.mode = "order_phone"
            self.api.send_message(chat_id, "Для перевірки: останні 4 цифри телефону, вказаного в замовленні.", CANCEL_MENU)
            return

        if self._order_locked(chat_id):
            sess.mode, sess.data = None, {}
            self.api.send_message(chat_id, "Забагато невдалих спроб. Спробуйте через годину або зверніться до менеджера.", MAIN_MENU)
            return
        last4 = re.sub(r"\D", "", text)
        if len(last4) != 4:
            self.api.send_message(chat_id, "Потрібно рівно 4 цифри.", CANCEL_MENU)
            return
        try:
            info = self.orders.find(sess.data["number"], last4)
        except Exception as exc:
            log.warning("order lookup failed: %s", type(exc).__name__)
            sess.mode, sess.data = None, {}
            self.api.send_message(chat_id, "Не вдалося перевірити зараз. Спробуйте пізніше або зв’яжіться з менеджером.", MAIN_MENU)
            return
        if info:
            log.info("order_found status=%s", info.status)
            sess.mode, sess.data = None, {}
            self.api.send_message(chat_id, info.describe(), MAIN_MENU)
            return
        self.order_misses.setdefault(chat_id, []).append(self.clock())
        attempts = sess.data.get("attempts", 0) + 1
        if attempts >= MAX_ORDER_ATTEMPTS:
            sess.mode, sess.data = None, {}
            self.api.send_message(chat_id, "Не знайшов такого замовлення.", MAIN_MENU)
            self.api.send_message(chat_id, "Менеджер перевірить вручну — залиште контакт:", HUMAN_BUTTON)
            return
        sess.mode, sess.data = "order_number", {"attempts": attempts}
        self.api.send_message(chat_id, "Не знайшов замовлення з таким номером і телефоном. Перевірте номер і спробуйте ще раз.", CANCEL_MENU)
