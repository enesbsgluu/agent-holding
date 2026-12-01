"""The qanatone-agents cards, loaded into this repository's approval gate.

`tests/data/qanatone_authority.yaml` is the authority file rendered by qanatone-agents
(`generated/holding/authority.yaml`), copied at the commit named in the sidecar JSON.
These tests check behaviour, not just the levels read back from the file:
for every action of all its agents, C never runs before a person approves and never
runs after a rejection, B runs and notifies, A runs silently, an action that is not
on a card is denied, and first-month mode queues everything.
"""
import hashlib
import json
import re
from pathlib import Path

import pytest
import yaml

from agent_holding.holding import AuditLog, AuthorityGate

DATA = Path(__file__).parent / "data"
FILE = DATA / "qanatone_authority.yaml"
SOURCE = json.loads((DATA / "qanatone_authority.source.json").read_text(encoding="utf-8"))
DOC = yaml.safe_load(FILE.read_text(encoding="utf-8"))
ACTIONS = [(agent, action, level) for agent, card in DOC["agents"].items() for action, level in card["actions"].items()]


def gate(**kw):
    notes: list[str] = []
    g = AuthorityGate.from_yaml(FILE, AuditLog(), notify=notes.append, **kw)
    return g, notes


def test_vendored_file_is_the_rendered_one():
    assert hashlib.sha256(FILE.read_bytes()).hexdigest() == SOURCE["sha256"], "edited by hand? copy it again from qanatone-agents"
    assert DOC["source"] == "qanatone-agents" and len(DOC["agents"]) == 37


@pytest.mark.parametrize("agent,action,level", ACTIONS, ids=[f"{a}.{b}" for a, b, _ in ACTIONS])
def test_gate_enforces_the_card(agent, action, level):
    g, notes = gate()
    ran = []
    d = g.request(agent, action, {"x": 1}, lambda p: ran.append(p) or "done")
    if level == "C":
        assert d.status == "queued" and ran == [] and notes            # nothing happens before a person approves
        rejected = g.decide(d.ticket, approve=False, by="human_ops")
        assert rejected.status == "denied" and ran == []                 # a rejection never runs it
        d2 = g.request(agent, action, {"x": 2}, lambda p: ran.append(p) or "done")
        assert g.decide(d2.ticket, approve=True, by="human_owner").status == "executed" and ran == [{"x": 2}]
    elif level == "B":
        assert d.status == "executed-notified" and ran == [{"x": 1}] and notes
    else:
        assert level == "A" and d.status == "executed" and ran == [{"x": 1}] and notes == []


@pytest.mark.parametrize("agent", sorted(DOC["agents"]))
def test_action_not_on_the_card_is_denied(agent):
    g, _ = gate()
    ran = []
    d = g.request(agent, "wire_money_to_supplier", {}, lambda p: ran.append(p))
    assert d.status == "denied" and "not on the agent's authority card" in d.reason and ran == []


def test_first_month_mode_queues_every_action():
    g, _ = gate(first_month_mode=True)
    for agent, action, _ in ACTIONS:
        assert g.request(agent, action, {}, lambda p: None).status == "queued"


def test_commitments_are_level_c_here_too():
    """The holding's level-C patterns are checked on this side as well, so the runtime does not
    depend on the other repository's linter having run."""
    patterns = [re.compile(p) for p in DOC["level_c_actions"]]
    bad = [f"{a}.{b}={lv}" for a, b, lv in ACTIONS if any(p.search(b) for p in patterns) and lv != "C"]
    assert bad == []


def test_anyone_can_switch_an_agent_off_and_the_owner_is_logged():
    g, notes = gate()
    agent = "booking"
    owner = DOC["agents"][agent]["kill_switch_owner"]
    g.kill(agent, by="human_legal")                                     # not the owner: still allowed
    d = g.request(agent, next(iter(DOC["agents"][agent]["actions"])), {}, lambda p: None)
    assert d.status == "denied" and "disabled by human_legal" in d.reason
    ev = g.audit.by_event("agent.disabled")[-1]
    assert ev["data"]["by"] == "human_legal" and ev["data"]["owner"] == owner
    assert any(owner in n for n in notes)
