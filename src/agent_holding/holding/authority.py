"""Authority cards and the A/B/C approval gate."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from .audit import AuditLog

LEVELS = ("A", "B", "C")


@dataclass
class Decision:
    status: str                 # "executed" | "executed-notified" | "queued" | "denied"
    level: str | None
    ticket: int | None = None
    result: Any = None
    reason: str = ""


@dataclass
class Ticket:
    id: int
    agent: str
    action: str
    payload: dict
    run: Callable[[dict], Any]
    state: str = "pending"      # pending | approved | rejected
    decided_by: str | None = None


@dataclass
class ApprovalQueue:
    tickets: dict[int, Ticket] = field(default_factory=dict)
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    def add(self, agent: str, action: str, payload: dict, run: Callable[[dict], Any]) -> Ticket:
        t = Ticket(next(self._ids), agent, action, payload, run)
        self.tickets[t.id] = t
        return t

    def pending(self) -> list[Ticket]:
        return [t for t in self.tickets.values() if t.state == "pending"]


class AuthorityGate:
    def __init__(self, cards: dict, audit: AuditLog, first_month_mode: bool = False,
                 notify: Callable[[str], None] | None = None):
        self.cards, self.audit, self.first_month = cards, audit, first_month_mode
        self.queue = ApprovalQueue()
        self.notify = notify or (lambda msg: None)
        self.disabled: dict[str, str] = {}          # agent -> who pressed the off switch

    @classmethod
    def from_yaml(cls, path: Path, audit: AuditLog, **kw) -> "AuthorityGate":
        cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(cfg["agents"], audit, kw.pop("first_month_mode", cfg.get("first_month_mode", False)), **kw)

    def level(self, agent: str, action: str) -> str | None:
        lvl = self.cards.get(agent, {}).get("actions", {}).get(action)
        if lvl is None:
            return None
        return "C" if self.first_month else lvl

    def kill(self, agent: str, by: str) -> None:
        """Anyone may press an agent's off switch: stopping a misbehaving agent must never wait for
        the right person. Who pressed it is logged, and so is the card's owner, who is notified."""
        self.disabled[agent] = by
        owner = self.cards.get(agent, {}).get("kill_switch_owner")
        event = {"agent": agent, "by": by}
        if owner:
            event["owner"] = owner
            if owner != by:
                self.notify(f"{agent} was switched off by {by}; owner: {owner}")
        self.audit.append("governance", "agent.disabled", event)

    def request(self, agent: str, action: str, payload: dict, run: Callable[[dict], Any],
                force_c: str | None = None) -> Decision:
        """`force_c` names why an action that the card lets run must wait for a person this time
        (shadow mode, low confidence). It can only raise the level to C, never lower it."""
        if agent in self.disabled:
            self.audit.append(agent, "action.denied", {"action": action, "reason": "agent-disabled"})
            return Decision("denied", None, reason=f"agent disabled by {self.disabled[agent]}")
        lvl = self.level(agent, action)
        if lvl is None:
            self.audit.append(agent, "action.denied", {"action": action, "reason": "not-on-authority-card"})
            return Decision("denied", None, reason="action not on the agent's authority card")
        if lvl == "C" or force_c:
            t = self.queue.add(agent, action, payload, run)
            event = {"action": action, "ticket": t.id}
            if force_c and lvl != "C":
                event.update(forced=force_c, card_level=lvl)
            self.audit.append(agent, "action.queued", event)
            self.notify(f"approval needed: #{t.id} {agent}.{action}")
            return Decision("queued", "C", ticket=t.id)
        result = run(payload)
        self.audit.append(agent, "action.executed", {"action": action, "level": lvl})
        if lvl == "B":
            self.notify(f"{agent} did {action}; reply to undo")
            return Decision("executed-notified", lvl, result=result)
        return Decision("executed", lvl, result=result)

    def decide(self, ticket_id: int, approve: bool, by: str) -> Decision:
        t = self.queue.tickets[ticket_id]
        if t.state != "pending":
            raise ValueError(f"ticket {ticket_id} already {t.state}")
        t.state, t.decided_by = ("approved" if approve else "rejected"), by
        self.audit.append("workflow", f"ticket.{t.state}", {"ticket": t.id, "action": t.action, "by": by})
        if not approve:
            return Decision("denied", "C", ticket=t.id, reason=f"rejected by {by}")
        return Decision("executed", "C", ticket=t.id, result=t.run(t.payload))
