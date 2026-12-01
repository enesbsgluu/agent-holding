"""Lifecycle hooks around every request: deterministic code that runs regardless of what the model does.

Stages: pre_input -> post_retrieval -> pre_release -> post_release.
A hook receives the mutable context dict and may modify it or raise HookBlock.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Callable

STAGES = ("pre_input", "post_retrieval", "pre_release", "post_release")


class HookBlock(Exception):
    def __init__(self, stage: str, reason: str):
        super().__init__(f"{stage}: {reason}")
        self.stage, self.reason = stage, reason


class HookRegistry:
    def __init__(self):
        self.hooks: dict[str, list[tuple[str, Callable[[dict], None]]]] = defaultdict(list)

    def on(self, stage: str, name: str):
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage}")

        def deco(fn: Callable[[dict], None]):
            self.hooks[stage].append((name, fn))
            return fn
        return deco

    def run(self, stage: str, ctx: dict) -> None:
        for name, fn in self.hooks.get(stage, []):
            ctx.setdefault("hooks_ran", []).append(f"{stage}:{name}")
            fn(ctx)
