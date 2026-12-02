"""Replay provider (docs/RUNTIME.md acceptance criterion 7): CI reads recorded replies and fails on a miss."""
import pytest

from agent_holding.llm import Completion, ResponseCache
from agent_holding.llm.replay import ReplayLLM, ReplayMiss


def recorded(tmp_path):
    cache = ResponseCache(tmp_path)
    key = ResponseCache.key("gemini-x", "rules", "write a headline", 0.0)
    cache.put(key, Completion('{"output": "ok"}', "gemini-x", {"output": 3}))
    return ReplayLLM("gemini-x", cache)


def test_a_recorded_prompt_replays(tmp_path):
    c = recorded(tmp_path).complete("rules", "write a headline")
    assert c.text == '{"output": "ok"}' and c.usage["replayed"] == 1


def test_one_changed_character_is_a_miss(tmp_path):
    with pytest.raises(ReplayMiss, match="record"):
        recorded(tmp_path).complete("rules", "write a headlinE")


def test_a_changed_stable_prefix_or_temperature_is_a_miss(tmp_path):
    llm = recorded(tmp_path)
    with pytest.raises(ReplayMiss):
        llm.complete("rules.", "write a headline")
    with pytest.raises(ReplayMiss):
        llm.complete("rules", "write a headline", temperature=0.2)


def test_replay_never_writes(tmp_path):
    llm = recorded(tmp_path)
    before = sorted(p.name for p in tmp_path.rglob("*.json"))
    with pytest.raises(ReplayMiss):
        llm.complete("rules", "other")
    assert sorted(p.name for p in tmp_path.rglob("*.json")) == before
