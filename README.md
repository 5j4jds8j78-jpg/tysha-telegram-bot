# Tysha shop assistant: a Telegram bot that answers from the shop's own catalog

> **Demo project.** «Тиша» is a fictional loose-leaf tea shop, the same one as in the
> [WooCommerce demo](https://github.com/5j4jds8j78-jpg/tysha-woocommerce). The bot's catalog is
> generated from that shop's demo importer, so prices and products match. Nothing is sold.

![Cover](screenshots/cover_1600x1200.jpg)

## What it does

| Feature | How |
| --- | --- |
| **Answers questions** about products, prices, delivery, payment, returns | Keyword retrieval picks the relevant catalog/FAQ items, Claude (`claude-haiku-5-5` by default) writes a short Ukrainian answer **from those items only** |
| **No invented prices** | Every amount in an AI answer is checked against the catalog and delivery terms; an unknown number discards the AI answer and the bot falls back to a template answer |
| **Polite refusal** outside the shop's scope | Nothing relevant retrieved → refusal plus a "contact a human" button, **without** an API call |
| **Product cards** | Photo, price (incl. variants and sale price), brewing info, "open in shop" link |
| **"Підібрати чай" quiz** | 3 questions → recommendation, an alternative and a matching accessory. Deterministic, tunable in `data/tags.json` |
| **Lead form / handoff to a human** | Name + phone (typed or the "share my number" button) → message to the admin chat with the customer's last question. The manager **replies to that message** and the bot forwards the reply to the customer |
| **Order status** | Order number + last 4 phone digits. Demo JSON offline, WooCommerce REST API (`/wp-json/wc/v3/orders/<id>`) when keys are set |
| **Rate limiting** | Per-user token bucket (burst 6, 12/min by default), one polite warning per 30 s |
| **Logging without PII** | Logs carry event names and a salted hash of the user id; never names, phones or message text |
| **Offline mode** | No `ANTHROPIC_API_KEY` → the same retrieval with template answers. The bot is fully usable, just less conversational |

Screens (drawn by the simulator, see below):
[FAQ](screenshots/01_faq.png) ·
[catalog](screenshots/02_catalog.png) ·
[quiz](screenshots/03_quiz.png) ·
[lead form](screenshots/04_lead.png) ·
[manager's chat](screenshots/05_manager_chat.png) ·
[order status](screenshots/06_order.png) ·
[off-topic / prompt injection](screenshots/07_offtopic.png)

## Run it

Python 3.10+. The bot has **no third-party dependencies** (Telegram and Claude are called
over HTTPS with `urllib`); `pytest` and `Pillow` are only for tests and screenshots.

```bash
# 1. Try it without Telegram: replays sample dialogues in the terminal
python -m bot.simulate
python -m bot.simulate --chat            # type your own messages

# 2. Real bot
cp .env.example .env                     # BOT_TOKEN from @BotFather, ADMIN_CHAT_ID, optional ANTHROPIC_API_KEY
python -m bot

# Tests
pip install -r requirements.txt
python -m pytest

# Portfolio images
python -m bot.simulate --render screenshots/
python tools/make_cover.py

# Rebuild the catalog from the WooCommerce demo
python tools/sync_catalog.py ../wp_shop/demo/import.php
```

`python -m bot.simulate --live` uses the API key from `.env`, so you can compare AI answers with
the offline ones on the same dialogues.

## Architecture

```
Telegram ──long polling──> bot/main.py ──update dict──> bot/handlers.py (Dispatcher)
                                                         │  menu, catalog, quiz, lead form,
                                                         │  order status, rate limit, sessions
                                       ┌─────────────────┼──────────────────┐
                               bot/assistant.py     bot/quiz.py        bot/orders.py
                               answer + guards      3 questions        demo JSON / WooCommerce REST
                                 │        │
                       bot/knowledge.py  bot/llm.py
                       catalog + FAQ,    Claude Messages API
                       stemmed keyword   (urllib, no SDK)
                       retrieval
                                 │
                       data/catalog.json  <── tools/sync_catalog.py <── WooCommerce demo importer
                       data/faq.json, data/tags.json
```

- **`handlers.Dispatcher`** gets raw Bot API updates and talks to anything with `send_message` /
  `send_photo` / `answer_callback_query`. Production passes `telegram_api.BotAPI`; the tests and
  the simulator pass a recorder. Every flow is testable without the network.
- **Retrieval** is stemmed keywords with IDF weights, phrase bonuses and two filters
  ("без кофеїну", "до 200 грн"). For a catalog of tens to a few hundred items this is accurate,
  explainable and free; embeddings would be the next step for thousands of items.
- **The prompt** contains only the retrieved items (plus delivery basics). The model must answer
  `NO_ANSWER` when the facts are not there and lists recommended product slugs on its last line;
  slugs that were not in the context are ignored.
- **Failures degrade, not break:** Claude timeout / 5xx / no credits → offline answer;
  admin chat unreachable → the customer is told the lead was not sent; order API down → apology
  and a human.

### Known limits (on purpose, for a demo)

- Sessions live in memory: a restart forgets half-filled forms. For production: SQLite or Redis.
- Updates are handled one by one; a slow Claude call delays other users by a few seconds.
  For a busy shop: a webhook plus a worker pool, or aiogram 3 (not available in the offline build
  environment, so the client here is a ~110-line `urllib` one).
- No conversation memory beyond the previous question.
- Order tracking numbers (ТТН) come only from demo data; the WooCommerce client returns status
  and total. Where a shop stores its ТТН depends on its Nova Poshta plugin.

## Project layout

```
bot/            config, telegram_api, llm, knowledge, assistant, quiz, orders, ratelimit,
                handlers, main (polling), simulate (CLI), render (screenshots only)
data/           catalog.json (generated), tags.json, faq.json, demo_orders.json, images/
tests/          57 pytest tests: retrieval, refusal and price guard, lead forwarding,
                manager reply, rate limit, quiz, orders, API clients, catalog sync, no PII in logs
tools/          sync_catalog.py, make_cover.py, fonts/
screenshots/    1080×1920 chat screens + 1600×1200 cover
```

## How it was made

Built by Eduard Tsapenko with an AI-assisted workflow (Claude Code): the architecture, prompts
and guard rules were specified and reviewed by hand, the code is covered by tests, and every
screen in `screenshots/` is generated from a real run of the dialogue simulator.

License: MIT (code). Photos CC0, fonts OFL. See [CREDITS.txt](CREDITS.txt).
