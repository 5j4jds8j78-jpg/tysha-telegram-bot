"""Order status lookup: demo JSON offline, WooCommerce REST API when configured.

The customer gives an order number and the last 4 digits of the phone used in the
order; the bot shows the status only when both match, so a guessed number reveals
nothing.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from .config import DATA_DIR

log = logging.getLogger(__name__)

STATUS_TEXT = {
    "pending": "очікує оплати",
    "on-hold": "чекаємо підтвердження оплати",
    "processing": "оплачено, готуємо до відправки",
    "completed": "відправлено",
    "cancelled": "скасовано",
    "refunded": "кошти повернуто",
    "failed": "оплата не пройшла",
}


@dataclass
class OrderInfo:
    number: str
    status: str
    total: int | None = None
    tracking: str | None = None

    def describe(self) -> str:
        status = STATUS_TEXT.get(self.status, html.escape(self.status))
        text = f"Замовлення №{html.escape(self.number)}: {status}."
        if self.total is not None:
            text += f" Сума: {self.total} ₴."
        if self.tracking:
            text += f"\nТТН Нової Пошти: <code>{html.escape(self.tracking)}</code>"
        return text


class OrderSource(Protocol):
    def find(self, number: str, phone_last4: str) -> OrderInfo | None: ...


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


class DemoOrders:
    def __init__(self, path: Path = DATA_DIR / "demo_orders.json"):
        self._orders = json.loads(path.read_text(encoding="utf-8"))["orders"]

    def find(self, number: str, phone_last4: str) -> OrderInfo | None:
        o = self._orders.get(_digits(number))
        if not o or o["phone_last4"] != _digits(phone_last4)[-4:]:
            return None
        return OrderInfo(_digits(number), o["status"], o.get("total"), o.get("tracking"))


class WooCommerceOrders:
    """GET /wp-json/wc/v3/orders/<id> with a read-only REST API key (HTTPS + Basic auth)."""

    def __init__(self, base_url: str, key: str, secret: str, timeout: float = 10.0, opener: Callable = urllib.request.urlopen):
        if not base_url.startswith("https://"):
            raise ValueError("WC_URL must be https:// (keys are sent with Basic auth)")
        self.base_url = base_url.rstrip("/")
        self._auth = base64.b64encode(f"{key}:{secret}".encode()).decode()
        self.timeout = timeout
        self._open = opener

    def find(self, number: str, phone_last4: str) -> OrderInfo | None:
        order_id = _digits(number)
        if not order_id:
            return None
        req = urllib.request.Request(
            f"{self.base_url}/wp-json/wc/v3/orders/{order_id}",
            headers={"Authorization": f"Basic {self._auth}", "Accept": "application/json"},
        )
        try:
            with self._open(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            log.warning("WooCommerce HTTP %s", exc.code)
            raise
        phone = _digits(data.get("billing", {}).get("phone", ""))
        if len(phone) < 4 or phone[-4:] != _digits(phone_last4)[-4:]:
            return None
        try:
            total = round(float(data.get("total", "")))
        except ValueError:
            total = None
        return OrderInfo(str(data.get("number") or order_id), data.get("status", ""), total, None)
