"""Run the bot with long polling: python -m bot"""

from __future__ import annotations

import logging
import time

from .assistant import Assistant
from .config import ConfigError, Settings
from .handlers import Dispatcher
from .knowledge import KnowledgeBase
from .leadstore import LeadStore
from .llm import ClaudeClient
from .orders import DemoOrders, WooCommerceOrders
from .telegram_api import BotAPI, TelegramError

log = logging.getLogger("bot")


def build(settings: Settings, api) -> Dispatcher:
    kb = KnowledgeBase.load()
    llm = ClaudeClient(settings.anthropic_api_key, settings.claude_model) if settings.ai_enabled else None
    if settings.wc_url and settings.wc_key and settings.wc_secret:
        orders = WooCommerceOrders(settings.wc_url, settings.wc_key, settings.wc_secret)
    else:
        orders = DemoOrders()
    leads = LeadStore(settings.state_dir / "leads.json")
    return Dispatcher(settings, kb, api, Assistant(kb, llm), orders, leads=leads)


class Backoff:
    """1, 2, 4 ... seconds, capped; reset after a successful request."""

    def __init__(self, base: float = 1.0, cap: float = 60.0):
        self.base, self.cap, self.n = base, cap, 0

    def next(self) -> float:
        delay = min(self.cap, self.base * 2**self.n)
        self.n += 1
        return delay

    def reset(self) -> None:
        self.n = 0


def _fatal(exc: TelegramError) -> str | None:
    if exc.code == 401:
        return "Telegram rejected BOT_TOKEN (401 Unauthorized). Check the token in .env or create a new one in @BotFather."
    if exc.code == 409:
        return "Another instance is polling with this token (or a webhook is set). Stopping."
    return None


def connect(api: BotAPI, sleep=time.sleep) -> dict | None:
    backoff = Backoff()
    while True:
        try:
            return api.call("getMe")
        except TelegramError as exc:
            reason = _fatal(exc)
            if reason:
                log.error(reason)
                return None
            delay = backoff.next()
            log.warning("getMe failed (%s), retrying in %.0f s", exc, delay)
            sleep(delay)


def poll(api: BotAPI, dispatcher: Dispatcher, sleep=time.sleep, max_cycles: int | None = None) -> int:
    offset = None
    backoff = Backoff()
    last_cleanup = time.monotonic()
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        cycles += 1
        try:
            updates = api.get_updates(offset, timeout=30)
            backoff.reset()
        except TelegramError as exc:
            reason = _fatal(exc)
            if reason:
                log.error(reason)
                return 1
            delay = max(backoff.next(), float(exc.retry_after or 0))
            log.warning("getUpdates failed (%s), retrying in %.0f s", exc, delay)
            sleep(delay)
            continue
        except Exception as exc:  # anything unexpected must not kill the bot
            delay = backoff.next()
            log.warning("getUpdates crashed (%s), retrying in %.0f s", type(exc).__name__, delay)
            sleep(delay)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            try:
                dispatcher.handle(update)
            except Exception:
                # Log the traceback but not the update: it contains the user's text.
                log.exception("failed to handle update %s", update.get("update_id"))
        if time.monotonic() - last_cleanup > 600:
            dispatcher.cleanup()
            last_cleanup = time.monotonic()
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        log.error("Bad .env: %s", exc)
        return 1
    if not settings.bot_token:
        log.error("BOT_TOKEN is not set. Copy .env.example to .env and fill it in, or try: python -m bot.simulate")
        return 1
    if settings.default_salt:
        log.warning("LOG_SALT is the default value; set a random one so hashed user ids in logs cannot be enumerated.")
    api = BotAPI(settings.bot_token)
    me = connect(api)
    if me is None:
        return 1
    log.info(
        "started as @%s | AI: %s | admin chat: %s",
        me.get("username"),
        settings.claude_model if settings.ai_enabled else "off (offline keyword mode)",
        "set" if settings.admin_chat_id is not None else "NOT SET (leads will fail)",
    )
    try:
        api.call(
            "setMyCommands",
            commands=[
                {"command": "start", "description": "Головне меню"},
                {"command": "help", "description": "Що вміє бот"},
                {"command": "cancel", "description": "Скасувати дію"},
            ],
        )
    except TelegramError as exc:
        log.warning("setMyCommands failed (%s); the bot works without the command menu", exc)
    return poll(api, build(settings, api))
