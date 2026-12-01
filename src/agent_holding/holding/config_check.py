"""Configuration-integrity check: the config files, the skills on disk and the
agents the orchestrator actually uses must all agree, or the build fails.

This mirrors the "single source of truth, validated against disk in CI" pattern
used by well-run agent catalogs: a config that drifts from the code is a silent
way for authority or capability to change without review. `holding verify-config`
runs every check and names each disagreement.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "config"
SKILLS = ROOT / "skills"

LEVELS = {"A", "B", "C"}
# Agents the orchestrator wires by name; each must exist on an authority card.
REQUIRED_AGENTS = {"gatekeeper", "retrieval", "analyst", "compliance", "workflow", "governance", "content"}


def _check_authority(problems: list[str]) -> dict:
    cfg = yaml.safe_load((CONFIG / "holding.yaml").read_text(encoding="utf-8"))
    agents = cfg.get("agents", {})
    for name, card in agents.items():
        if not card.get("role"):
            problems.append(f"agent '{name}' has no role")
        for action, lvl in (card.get("actions") or {}).items():
            if lvl not in LEVELS:
                problems.append(f"agent '{name}' action '{action}' has level '{lvl}', not one of A/B/C")
        if "budget_tokens" not in card:
            problems.append(f"agent '{name}' has no budget_tokens (use 0 for none)")
    missing = REQUIRED_AGENTS - set(agents)
    if missing:
        problems.append(f"authority cards missing for orchestrator agents: {sorted(missing)}")
    extra = set(agents) - REQUIRED_AGENTS
    if extra:
        problems.append(f"authority cards for unknown agents (not wired in the orchestrator): {sorted(extra)}")
    if not cfg.get("red_lines"):
        problems.append("holding.yaml declares no red_lines")
    return agents


def _check_skills(problems: list[str]) -> None:
    seen = set()
    for p in sorted(SKILLS.glob("*.md")):
        text = p.read_text(encoding="utf-8")
        m = re.match(r"---\n(.*?)\n---\n", text, re.S)
        if not m:
            problems.append(f"skill '{p.name}' has no frontmatter block")
            continue
        meta = yaml.safe_load(m.group(1)) or {}
        for field in ("name", "description", "triggers"):
            if not meta.get(field):
                problems.append(f"skill '{p.name}' frontmatter is missing '{field}'")
        name = meta.get("name")
        if name in seen:
            problems.append(f"skill name '{name}' is defined more than once")
        seen.add(name)
        if meta.get("triggers") and not isinstance(meta["triggers"], list):
            problems.append(f"skill '{p.name}' triggers must be a list")
    if not seen:
        problems.append("no skills found on disk")


def _check_tools(problems: list[str]) -> None:
    from ..security import ToolRegistry
    reg = ToolRegistry.from_files(CONFIG / "tools.yaml", CONFIG / "tools.lock.json")
    for st in reg.status.values():
        if not st.enabled:
            problems.append(f"tool '{st.name}' is disabled: {st.reason}")


def _check_thresholds(problems: list[str]) -> None:
    floors = yaml.safe_load((CONFIG / "eval_thresholds.yaml").read_text(encoding="utf-8")) or {}
    for k, v in floors.items():
        if not isinstance(v, (int, float)) or not 0 <= v <= 1:
            problems.append(f"eval threshold '{k}' = {v} is not a fraction in [0, 1]")


def verify() -> list[str]:
    problems: list[str] = []
    _check_authority(problems)
    _check_skills(problems)
    _check_tools(problems)
    _check_thresholds(problems)
    return problems
