"""Per-agent token budget. When a budget is exhausted the agent stops and says so;
it never keeps spending silently."""
from __future__ import annotations

from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class BudgetMeter:
    limits: dict[str, int]                       # agent -> max tokens per run/day
    used: dict[str, int] = field(default_factory=dict)

    def charge(self, agent: str, tokens: int) -> None:
        limit = self.limits.get(agent)
        new = self.used.get(agent, 0) + tokens
        if limit is not None and new > limit:
            raise BudgetExceeded(f"{agent}: budget {limit} tokens exceeded ({new})")
        self.used[agent] = new

    def remaining(self, agent: str) -> int | None:
        limit = self.limits.get(agent)
        return None if limit is None else limit - self.used.get(agent, 0)
