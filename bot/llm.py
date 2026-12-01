"""Claude Messages API over HTTPS with urllib (the official SDK is not required)."""

from __future__ import annotations

import http.client
import json
import logging
import urllib.error
import urllib.request
from typing import Callable

log = logging.getLogger(__name__)

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"


class LLMError(RuntimeError):
    pass


class ClaudeClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 25.0,
        opener: Callable = urllib.request.urlopen,
        disable_thinking: bool = True,
    ):
        self.disable_thinking = disable_thinking
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self._open = opener

    def complete(self, system: str, messages: list[dict], max_tokens: int = 1024) -> str:
        # Claude Haiku 5.5 (per its migration guide): omit temperature/top_p/top_k; adaptive thinking is on
        # by default and its tokens count toward max_tokens. A short grounded answer does not need thinking,
        # so it is switched off explicitly (allowed at effort "high" or below, the default).
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        }
        if self.disable_thinking:
            payload["thinking"] = {"type": "disabled"}
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            API_URL,
            data=body,
            method="POST",
            headers={
                "content-type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": API_VERSION,
            },
        )
        try:
            with self._open(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # The error body says what is wrong (bad key, no credits, unknown model); it holds no user data.
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise LLMError(f"Anthropic API HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, http.client.HTTPException) as exc:
            raise LLMError(f"Anthropic API request failed: {type(exc).__name__}") from exc

        stop = data.get("stop_reason")
        if stop not in ("end_turn", "stop_sequence"):
            # "max_tokens" = truncated answer (no products line), "refusal" = declined by safety classifiers.
            raise LLMError(f"Anthropic API stop_reason={stop}")

        parts = [block.get("text", "") for block in data.get("content", []) if block.get("type") == "text"]
        text = "".join(parts).strip()
        if not text:
            raise LLMError("Anthropic API returned no text")
        usage = data.get("usage", {})
        log.info("claude ok model=%s in=%s out=%s", self.model, usage.get("input_tokens"), usage.get("output_tokens"))
        return text
