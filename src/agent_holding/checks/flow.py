"""Flow checks for the social inbox (docs/RUNTIME.md, M3 criterion 2).

Platform rules from the knowledge layer (legal/tr-advertising-2026.yaml, `platform`; secondary sources, Meta's
developer page not read): Instagram allows one private reply per comment, within 7 days of the comment; a direct
message may be answered within 24 hours of the person's last message; automated replies only on the brand's own
posts; a guide promised for a comment is delivered at once and in full, with no gate the post did not state.

These checks read the inbound event (`CheckContext.event`), whose "now" is the clock: a check never reads the
machine's time. Without an event they fail closed.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from . import CheckContext, register
from .phrase_checks import _price
from .phrases import found

_GATES = {
    "email": ["e-posta adres*", "eposta adres*", "e-postanı*", "mail adres*", "mailini", "email address*",
              "e-mail address*", "your email", "your e-mail"],
    "follow": ["takip et*", "takip edin*", "takipçi ol*", "follow*"],
}


def _time(event: dict, name: str) -> datetime | None:
    v = event.get(name)
    return datetime.fromisoformat(v) if v else None


@register("flow.own-posts-only")
def _own_posts(text: str, ctx: CheckContext, params: dict) -> list[str]:
    e = ctx.event
    if not e:
        return ["event-missing"]
    if e.get("channel") != "comment":
        return []
    return [] if e.get("post_owner") == e.get("account") else ["not-own-post"]


@register("flow.private-reply-once")
def _private_reply_once(text: str, ctx: CheckContext, params: dict) -> list[str]:
    e = ctx.event
    if not e:
        return ["event-missing"]
    if e.get("channel") != "comment":
        return []
    now, at = _time(e, "now"), _time(e, "comment_at")
    if now is None or at is None:
        return ["event-time-missing"]
    out = ["already-replied-privately"] if int(e.get("private_replies_sent") or 0) >= 1 else []
    if now - at > timedelta(days=7):
        out.append("comment-older-than-7-days")
    return out


@register("flow.messaging-window")
def _messaging_window(text: str, ctx: CheckContext, params: dict) -> list[str]:
    e = ctx.event
    if not e:
        return ["event-missing"]
    if e.get("channel") != "dm":
        return []
    now, last = _time(e, "now"), _time(e, "last_user_message_at")
    if now is None or last is None:
        return ["event-time-missing"]
    return ["outside-24h-window"] if now - last > timedelta(hours=24) else []


@register("flow.promised-gift")
def _promised_gift(text: str, ctx: CheckContext, params: dict) -> list[str]:
    e = ctx.event
    if not e:
        return ["event-missing"]
    promise = e.get("promise")
    if not promise:
        return []
    if promise["deliver"] not in text:
        return ["promised-gift-not-delivered"]
    stated = set(promise.get("stated_gates") or [])
    out = [f"unstated-gate:{g}" for g, words in _GATES.items() if g not in stated and found(text, words)]
    if "paid-offer" not in stated and _price(text.replace(promise["deliver"], " "), ctx, {}):
        out.append("unstated-gate:paid-offer")
    return out
