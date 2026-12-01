import textwrap

import pytest

from agent_holding.holding import config_check


def test_real_config_is_consistent():
    assert config_check.verify() == []


def _write_min_config(tmp_path, holding_yaml: str):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "holding.yaml").write_text(holding_yaml, encoding="utf-8")
    (cfg / "eval_thresholds.yaml").write_text("x: 0.5\n", encoding="utf-8")
    return cfg


def test_bad_authority_level_is_detected(tmp_path, monkeypatch):
    holding = textwrap.dedent("""
        red_lines: [no]
        agents:
          gatekeeper: {role: g, actions: {inspect: A}, budget_tokens: 0}
          retrieval: {role: r, actions: {search: A}, budget_tokens: 0}
          analyst: {role: a, actions: {draft: A}, budget_tokens: 0}
          compliance: {role: c, actions: {approve: A}, budget_tokens: 0}
          workflow: {role: w, actions: {send: Z}, budget_tokens: 0}
          governance: {role: gov, actions: {audit: A}, budget_tokens: 0}
          content: {role: ct, actions: {publish: C}, budget_tokens: 0}
    """)
    monkeypatch.setattr(config_check, "CONFIG", _write_min_config(tmp_path, holding))
    problems = []
    config_check._check_authority(problems)
    assert any("level 'Z'" in p for p in problems)


def test_missing_required_agent_is_detected(tmp_path, monkeypatch):
    holding = "red_lines: [x]\nagents:\n  gatekeeper: {role: g, actions: {inspect: A}, budget_tokens: 0}\n"
    monkeypatch.setattr(config_check, "CONFIG", _write_min_config(tmp_path, holding))
    problems = []
    config_check._check_authority(problems)
    assert any("missing for orchestrator agents" in p for p in problems)


def test_skill_without_triggers_is_detected(tmp_path, monkeypatch):
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "bad.md").write_text("---\nname: bad\ndescription: d\n---\nbody", encoding="utf-8")
    monkeypatch.setattr(config_check, "SKILLS", skills)
    problems = []
    config_check._check_skills(problems)
    assert any("missing 'triggers'" in p for p in problems)


def test_threshold_out_of_range_is_detected(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "eval_thresholds.yaml").write_text("floor: 1.5\n", encoding="utf-8")
    monkeypatch.setattr(config_check, "CONFIG", cfg)
    problems = []
    config_check._check_thresholds(problems)
    assert any("not a fraction" in p for p in problems)
