"""Gemini provider with a fake transport: request shape, key handling, usage, retries, spending guard."""
import json

import pytest

from agent_holding.llm.gemini_provider import GeminiLLM, ProviderError, SafetyBlocked, SpendingBlocked

KEY = "test-key-not-real"


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, url, headers, body, timeout):
        self.requests.append((url, dict(headers), json.loads(body)))
        status, payload = self.responses.pop(0)
        return status, payload if isinstance(payload, bytes) else json.dumps(payload).encode()


def ok(text, thought=None, **usage):
    parts = ([{"text": thought, "thought": True}] if thought else []) + [{"text": text}]
    return 200, {"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}],
                 "usageMetadata": usage, "modelVersion": "gemini-test-001"}


def make(responses, **kw):
    t = FakeTransport(responses)
    sleeps = []
    return GeminiLLM(model="gemini-test", api_key=KEY, transport=t, sleep=sleeps.append, **kw), t, sleeps


def test_request_shape_and_key_only_in_header():
    llm, t, _ = make([ok('{"answer": "x"}')])
    llm.complete("SYSTEM RULES", "QUESTION: q", max_tokens=100, temperature=0.0)
    url, headers, body = t.requests[0]
    assert url.endswith("/models/gemini-test:generateContent") and KEY not in url
    assert headers["x-goog-api-key"] == KEY
    assert body["systemInstruction"]["parts"][0]["text"] == "SYSTEM RULES"
    assert body["contents"][0]["parts"][0]["text"] == "QUESTION: q"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["maxOutputTokens"] >= 8192        # floor leaves room after thinking
    assert KEY not in repr(llm)


def test_thought_parts_are_dropped_and_usage_is_mapped():
    llm, _, _ = make([ok('{"answer": "y"}', thought="private reasoning", promptTokenCount=120,
                         candidatesTokenCount=30, thoughtsTokenCount=50, cachedContentTokenCount=100)])
    c = llm.complete("s", "p")
    assert c.text == '{"answer": "y"}' and c.model == "gemini-test-001"
    assert c.usage == {"input": 120, "output": 80, "cache_read": 100, "cache_write": 0}


def test_rate_limit_is_retried_with_the_returned_delay():
    busy = (429, {"error": {"code": 429, "details": [{"retryDelay": "7s"}]}})
    llm, t, sleeps = make([busy, ok('{"answer": "z"}')])
    assert llm.complete("s", "p").text == '{"answer": "z"}'
    assert sleeps == [7.0] and len(t.requests) == 2


def test_network_timeout_is_retried(monkeypatch):
    import urllib.request

    from agent_holding.llm import gemini_provider
    calls = []

    def flaky(req, timeout):
        calls.append(1)
        raise TimeoutError("The read operation timed out")
    monkeypatch.setattr(urllib.request, "urlopen", flaky)
    status, body = gemini_provider._urllib_transport("https://x", {}, b"{}", 1)
    assert status == 599 and b"TimeoutError" in body
    llm, t, sleeps = make([(599, b"network error: TimeoutError"), ok('{"answer": "w"}')])
    assert llm.complete("s", "p").text == '{"answer": "w"}' and len(sleeps) == 1


def test_rate_limit_that_mentions_billing_is_retried_not_treated_as_payment():
    busy = (429, {"error": {"code": 429, "message": "You exceeded your current quota, please check your plan and billing details.",
                            "details": [{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
                                        {"retryDelay": "12s"}]}})
    llm, t, sleeps = make([busy, ok('{"answer": "v"}')])
    assert llm.complete("s", "p").text == '{"answer": "v"}' and sleeps == [12.0]


def test_daily_quota_stops_cleanly():
    from agent_holding.llm.gemini_provider import QuotaExhausted
    day = (429, {"error": {"code": 429, "message": "You exceeded your current quota, please check your plan and billing details.",
                           "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})
    llm, t, sleeps = make([day, ok("never")])
    with pytest.raises(QuotaExhausted):
        llm.complete("s", "p")
    assert len(t.requests) == 1 and sleeps == []


@pytest.mark.parametrize("status,payload", [
    (402, {"error": {"message": "Your prepayment credits are depleted."}}),
    (403, {"error": {"message": "permission denied"}}),
    (400, {"error": {"message": "Billing account is not active for this project"}}),
])
def test_spending_or_refused_project_stops_without_retry(status, payload):
    llm, t, sleeps = make([(status, payload), ok("never reached")])
    with pytest.raises(SpendingBlocked):
        llm.complete("s", "p")
    assert len(t.requests) == 1 and sleeps == []


def test_safety_block_has_its_own_error():
    llm, _, _ = make([(200, {"promptFeedback": {"blockReason": "SAFETY"}})])
    with pytest.raises(SafetyBlocked):
        llm.complete("s", "p")
    llm, _, _ = make([(200, {"candidates": [{"finishReason": "SAFETY"}]})])
    with pytest.raises(SafetyBlocked):
        llm.complete("s", "p")


def test_other_errors_do_not_leak_the_key():
    llm, _, _ = make([(400, {"error": {"message": "bad request"}})])
    with pytest.raises(ProviderError) as e:
        llm.complete("s", "p")
    assert KEY not in str(e.value)


def test_missing_key_is_reported(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ProviderError):
        GeminiLLM(model="m", transport=FakeTransport([]))


def test_invalid_reply_and_model_block_get_their_own_status(chunks):
    from agent_holding.llm.base import Completion
    from agent_holding.orchestrator import Holding
    from agent_holding.retrieval import RetrievalConfig

    class Garbled:
        name = "garbled"

        def complete(self, stable, prompt, *, max_tokens=800, temperature=0.0):
            return Completion("not json at all", "garbled", {"input": 1, "output": 1})

    class Blocked:
        name = "blocked"

        def complete(self, stable, prompt, *, max_tokens=800, temperature=0.0):
            raise SafetyBlocked("answer blocked: SAFETY")

    for llm, status in ((Garbled(), "invalid-reply"), (Blocked(), "model-blocked")):
        h = Holding(chunks=chunks, llm=llm, retrieval=RetrievalConfig(mode="bm25"))
        r = h.ask("How much did Acme Foods net sales increase?")
        assert r.status == status and r.answer == ""


def test_insufficient_reply_with_null_answer_is_accepted():
    from agent_holding.answer import parse_reply
    d = parse_reply('{"answer": null, "citations": [], "insufficient": true}')
    assert d["answer"] == "" and d["insufficient"] is True
    with pytest.raises(ValueError):
        parse_reply('{"answer": null, "citations": [], "insufficient": false}')


def test_blocked_draft_is_withheld_not_released(chunks, scripted):
    from agent_holding.orchestrator import Holding
    from agent_holding.retrieval import RetrievalConfig
    llm = scripted([{"answer": "Net sales increased 9.5%.", "citations": ["acme-2010#0"], "insufficient": False}])
    h = Holding(chunks=chunks, llm=llm, retrieval=RetrievalConfig(mode="bm25"))
    r = h.ask("How much did Acme Foods net sales increase?")
    assert r.status == "blocked" and r.answer == "" and "9.5%" in r.withheld
