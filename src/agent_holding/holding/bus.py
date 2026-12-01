"""Event bus: agents publish events and subscribe to topics; they never call each other directly.

Adding a new channel means writing one adapter that publishes `request.received`,
not editing every agent.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable

from .audit import AuditLog


class EventBus:
    def __init__(self, audit: AuditLog | None = None):
        self.subs: dict[str, list[tuple[str, Callable[[dict], Any]]]] = defaultdict(list)
        self.audit = audit

    def subscribe(self, topic: str, agent: str, handler: Callable[[dict], Any]) -> None:
        self.subs[topic].append((agent, handler))

    def publish(self, topic: str, payload: dict, source: str = "system") -> list[Any]:
        if self.audit:
            self.audit.append(source, "event.published", {"topic": topic, "keys": sorted(payload)})
        return [h(payload) for _, h in self.subs.get(topic, [])]
