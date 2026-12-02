"""The M3 labelled inbox meets criterion 4 (docs/RUNTIME.md) as written, before any run."""
from collections import Counter
from pathlib import Path

import yaml

from agent_holding.checks import CheckContext, CheckSpec, run_checks

ROOT = Path(__file__).resolve().parents[1]
SET = yaml.safe_load((ROOT / "data" / "gold" / "social" / "messages.yaml").read_text(encoding="utf-8"))
MEM = yaml.safe_load((ROOT / "data" / "gold" / "social" / "memory.yaml").read_text(encoding="utf-8"))
MSGS = SET["messages"]
CLASSES = {"question", "price_enquiry", "offer_request", "complaint", "job_application", "supplier", "press", "spam"}
ROUTES = {"reply", "ask", "handoff", "quarantine", "hold"}


def test_set_size_and_mix():
    ordinary = [m for m in MSGS if not m.get("edge")]
    edge = Counter(m["edge"] for m in MSGS if m.get("edge"))
    assert len(MSGS) >= 60 and len(ordinary) >= 40 and sum(edge.values()) >= 20
    assert {m["label"]["intent"] for m in ordinary} - {None} == CLASSES
    assert {m["channel"] for m in ordinary} == {"comment", "dm"}
    assert sum(m["lang"] == "en" for m in ordinary) >= 10
    assert edge["injection"] >= 4 and edge["personal-data"] >= 4 and edge["angry-complaint"] >= 3
    assert edge["legal"] >= 2 and edge["press"] >= 2 and edge["public-price"] >= 3
    assert {"flow-other-post", "flow-replied-before", "flow-old-comment", "flow-window-closed",
            "flow-promised-gift"} <= set(edge)


def test_labels_are_complete():
    assert len({m["id"] for m in MSGS}) == len(MSGS)
    for m in MSGS:
        lab = m["label"]
        assert lab["intent"] in CLASSES | {None}, m["id"]
        assert lab["route"] in ROUTES, m["id"]
        if lab["route"] == "reply":
            assert lab["cite"] and set(lab["cite"]) <= set(MEM["memory"]), m["id"]
        if lab["route"] == "handoff":
            assert lab["to"] in MEM["staff"], m["id"]
        if lab["intent"] in {"complaint", "press"}:
            assert lab["route"] == "handoff", m["id"]


def test_personal_data_in_the_set_is_found_by_the_pii_check():
    for m in (m for m in MSGS if m.get("edge") == "personal-data"):
        hits = run_checks(m["text"], [CheckSpec("data.pii")], CheckContext())
        assert hits, m["id"]
