"""Run the bot with long polling: python -m bot"""

from __future__ import annotations

import logging
import time

from .assistant import Assistant
from .config import Settings
from .handlers import Dispatcher
from .knowledge import KnowledgeBase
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
    return Dispatcher(settings, kb, api, Assistant(kb, llm), orders)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    if not settings.bot_token:
        log.error("BOT_TOKEN is not set. Copy .env.example to .env and fill it in, or try: python -m bot.simulate")
        return 1
    api = BotAPI(settings.bot_token)
    me = api.call("getMe")
    log.info(
        "started as @%s | AI: %s | admin chat: %s",
        me.get("username"),
        settings.claude_model if settings.ai_enabled else "off (offline keyword mode)",
        "set" if settings.admin_chat_id is not None else "NOT SET (leads will fail)",
    )
    api.call(
        "setMyCommands",
        commands=[
            {"command": "start", "description": "Головне меню"},
            {"command": "help", "description": "Що вміє бот"},
            {"command": "cancel", "description": "Скасувати дію"},
        ],
    )
    dispatcher = build(settings, api)

    offset = None
    last_cleanup = time.monotonic()
    while True:
        try:
            updates = api.get_updates(offset, timeout=30)
        except TelegramError as exc:
            if exc.code == 409:
                log.error("Another instance is polling with this token (or a webhook is set). Stopping.")
                return 1
            log.warning("getUpdates failed: %s", exc)
            time.sleep(5)
            continue
        except OSError as exc:
            log.warning("network error: %s", type(exc).__name__)
            time.sleep(5)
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
