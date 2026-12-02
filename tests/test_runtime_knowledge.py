"""The runtime reads the private knowledge layer into what checks need; without it, checks fail closed."""
import json
import os
from pathlib import Path

import pytest
import yaml

from agent_holding.runtime.knowledge import load_knowledge


def synthetic(tmp_path):
    (tmp_path / "behaviour").mkdir()
    (tmp_path / "behaviour" / "mechanisms.yaml").write_text(yaml.safe_dump({"version": "x", "mechanisms": {
        "anchoring": {"tier": "robust"}, "priming": {"tier": "contested"}}}), encoding="utf-8")
    (tmp_path / "behaviour" / "myth-phrases.yaml").write_text(yaml.safe_dump({"version": "x", "myths": {
        "brain-10": {"why": "w", "match": ["10% of our brain"]}}}), encoding="utf-8")
    return tmp_path


def test_loads_mechanism_tiers_and_myth_phrases(tmp_path):
    k = load_knowledge(synthetic(tmp_path))
    assert k == {"mechanisms": {"anchoring": "robust", "priming": "contested"}, "myth_phrases": ["10% of our brain"]}


def test_missing_layer_gives_an_empty_catalogue(tmp_path):
    assert load_knowledge(tmp_path / "nowhere") == {}


def test_the_step_passes_knowledge_and_sponsorship_to_the_checks(tmp_path):
    from agent_holding.runtime.step import Task, AgentStep
    t = Task("content-writer", input="brief", knowledge={"mechanisms": {"x": "robust"}}, sponsored=True)
    assert t.knowledge["mechanisms"] == {"x": "robust"} and t.sponsored is True


PRIVATE = Path(os.environ.get("HOLDING_KNOWLEDGE_DIR",
                              Path(__file__).resolve().parents[2] / "holding-private" / "knowledge" / "katman"))


@pytest.mark.skipif(not PRIVATE.is_dir(), reason="private knowledge layer not present")
def test_real_catalogue_gives_no_false_positive_on_the_clean_texts():
    from agent_holding.checks import CheckContext, CheckSpec, run_checks
    k = load_knowledge(PRIVATE)
    assert len(k["mechanisms"]) >= 40 and len(k["myth_phrases"]) >= 30
    data = json.loads((Path(__file__).resolve().parents[1] / "data/gold/marketing/check_mutation.json").read_text(encoding="utf-8"))
    hits = [(t, run_checks(t, [CheckSpec("claim.myth")], CheckContext(knowledge=k))) for t in data["clean"]]
    assert [h for h in hits if h[1]] == []
    assert run_checks("Kararların %95'i bilinçaltında verilir.", [CheckSpec("claim.myth")], CheckContext(knowledge=k))
