"""Which customer a lead message in the admin chat belongs to.

When the bot posts a lead to the admin chat it remembers {that message_id: customer chat_id}.
A manager's Reply is routed by reply_to_message.message_id only, never by parsing the text,
so nothing a customer types into the lead can redirect the answer to someone else.
Kept in a small JSON file so replies still work after a restart.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)


class LeadStore:
    def __init__(self, path: Path | None, limit: int = 1000):
        self.path = path
        self.limit = limit
        self._map: dict[str, int] = {}
        if path and path.is_file():
            try:
                self._map = {str(k): int(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
            except (ValueError, OSError, AttributeError):
                log.warning("lead store unreadable, starting empty")

    def put(self, admin_message_id: int, customer_chat_id: int) -> None:
        self._map[str(admin_message_id)] = int(customer_chat_id)
        while len(self._map) > self.limit:  # dicts keep insertion order: drop the oldest
            self._map.pop(next(iter(self._map)))
        self._save()

    def get(self, admin_message_id: int | None) -> int | None:
        return self._map.get(str(admin_message_id)) if admin_message_id is not None else None

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._map), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("lead store not saved: %s", type(exc).__name__)
