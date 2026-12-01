"""Gemini provider (live mode), standard library only.

The key is read from the GEMINI_API_KEY environment variable and sent in the
`x-goog-api-key` header, never in the URL, so it cannot end up in a log line,
an exception message or a traceback.

Spending guard: a 402, a 403 or any error that mentions billing stops the run at
once. The provider is meant for an unbilled (free-tier) project and must never
fall through to a paid one. 429 and 5xx are retried with back-off, honouring the
retry delay the API returns.

`stable` (rules, skills, retrieved sources) goes in `systemInstruction`; the
question goes in `contents`. Gemini caches a repeated prefix implicitly.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable

from .base import Completion, ModelBlocked

DEFAULT_MODEL = os.environ.get("HOLDING_GEMINI_MODEL", "gemini-3.8-flash")
MIN_OUTPUT_TOKENS = 8192
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# transport(url, headers, body_bytes, timeout) -> (status, body_bytes); replaced in tests
Transport = Callable[[str, dict, bytes, float], tuple[int, bytes]]


class SpendingBlocked(RuntimeError):
    """The API asked for payment or refused the project: stop, never retry."""


_PAYMENT_WORDS = (b"prepayment", b"credits are depleted", b"billing account", b"payment required", b"enable billing")


class QuotaExhausted(RuntimeError):
    """The free daily quota is used up: stop cleanly; the response cache lets a later run resume."""


class SafetyBlocked(ModelBlocked):
    """The model returned no answer because of a safety or policy block."""


class ProviderError(RuntimeError):
    pass


def _urllib_transport(url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:          # the error object carries the request; keep only status and body
        return e.code, e.read()
    except (TimeoutError, urllib.error.URLError, ConnectionError) as e:   # network trouble: retried like a 503
        return 599, f"network error: {type(e).__name__}".encode()


def _retry_delay(body: bytes, attempt: int) -> float:
    m = re.search(rb'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body)
    return min(float(m.group(1)) if m else 2.0 * 2 ** attempt, 90.0)


class GeminiLLM:
    def __init__(self, model: str = DEFAULT_MODEL, api_key: str | None = None, transport: Transport | None = None,
                 max_retries: int = 6, timeout: float = 120.0, sleep: Callable[[float], None] = time.sleep):
        key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        if not key:
            raise ProviderError("GEMINI_API_KEY is not set")
        self._key = key
        self.model = model
        self.name = f"gemini:{model}"
        self.transport = transport or _urllib_transport
        self.max_retries, self.timeout, self.sleep = max_retries, timeout, sleep

    def __repr__(self) -> str:                    # never show the key
        return f"GeminiLLM(model={self.model!r})"

    def complete(self, stable: str, prompt: str, *, max_tokens: int = 2000, temperature: float = 0.0) -> Completion:
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": stable}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            # thinking tokens count against maxOutputTokens, so a floor keeps room for the answer itself
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max(max_tokens, MIN_OUTPUT_TOKENS),
                                 "responseMimeType": "application/json"},
        }).encode("utf-8")
        headers = {"Content-Type": "application/json", "x-goog-api-key": self._key}
        url = API.format(model=self.model)
        for attempt in range(self.max_retries + 1):
            status, raw = self.transport(url, headers, body, self.timeout)
            if status == 200:
                return self._parse(raw)
            low = raw.lower()
            # 429 quota messages say "check your plan and billing details": a rate limit, not a payment request
            if status in (402, 403) or (status != 429 and any(w in low for w in _PAYMENT_WORDS)):
                raise SpendingBlocked(f"HTTP {status}: the API refused the project or asked for payment; run stopped")
            if status == 429 and b"perday" in low.replace(b"_", b""):
                raise QuotaExhausted("HTTP 429: the free daily quota for this model is used up; resume tomorrow")
            if status in (429, 500, 502, 503, 504, 599) and attempt < self.max_retries:
                self.sleep(_retry_delay(raw, attempt))
                continue
            raise ProviderError(f"HTTP {status}: {raw[:300].decode('utf-8', 'replace')}")
        raise ProviderError("retries exhausted")

    def _parse(self, raw: bytes) -> Completion:
        d = json.loads(raw)
        block = (d.get("promptFeedback") or {}).get("blockReason")
        if block:
            raise SafetyBlocked(f"prompt blocked: {block}")
        cands = d.get("candidates") or []
        if not cands:
            raise ProviderError("no candidates in the response")
        c = cands[0]
        finish = c.get("finishReason", "")
        if finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"):
            raise SafetyBlocked(f"answer blocked: {finish}")
        parts = (c.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        u = d.get("usageMetadata") or {}
        usage = {
            "input": int(u.get("promptTokenCount", 0)),
            "output": int(u.get("candidatesTokenCount", 0)) + int(u.get("thoughtsTokenCount", 0)),
            "cache_read": int(u.get("cachedContentTokenCount", 0)),
            "cache_write": 0,
        }
        if finish == "MAX_TOKENS" and not text.strip():
            raise ProviderError("answer cut off at max tokens before any text")
        return Completion(text, d.get("modelVersion") or self.model, usage)
