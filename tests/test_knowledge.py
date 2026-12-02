"""Guards for the knowledge layer (knowledge/*.yaml): the agents read these files, so their shape is checked
mechanically, the checks they name must exist or be planned, and no personal data may sit in them."""
import os
from pathlib import Path

import pytest
import yaml

from agent_holding.checks import CATALOGUE, PLANNED
from agent_holding.security.pii import mask_pii

# The knowledge layer is QANATONE's own research and lives in a private, encrypted repository, not here.
# Point HOLDING_KNOWLEDGE_DIR at a checkout of it; without it these guards are skipped.
KNOWLEDGE = Path(os.environ.get("HOLDING_KNOWLEDGE_DIR",
                                Path(__file__).resolve().parents[2] / "holding-private" / "knowledge" / "katman"))
if not KNOWLEDGE.is_dir():
    pytest.skip("knowledge layer not present (private; set HOLDING_KNOWLEDGE_DIR)", allow_module_level=True)
FILES = sorted(KNOWLEDGE.rglob("*.yaml"))
TIERS = {"robust", "conditional", "contested", "weak", "conceptual"}


def load(name: str) -> dict:
    return yaml.safe_load((KNOWLEDGE / name).read_text(encoding="utf-8"))


def test_there_is_a_knowledge_layer():
    names = {p.relative_to(KNOWLEDGE).as_posix() for p in FILES}
    assert {"behaviour/mechanisms.yaml", "legal/tr-advertising-2026.yaml", "marketing/geo-seo.yaml"} <= names


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(KNOWLEDGE).as_posix())
def test_every_file_loads_and_is_dated(path):
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(doc, dict) and doc.get("version")


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(KNOWLEDGE).as_posix())
def test_no_personal_data_in_knowledge(path):
    _, found = mask_pii(path.read_text(encoding="utf-8"))
    assert found == []


def test_mechanisms_have_tier_name_and_sources():
    mech = load("behaviour/mechanisms.yaml")["mechanisms"]
    assert len(mech) >= 40
    for mid, m in mech.items():
        assert m["tier"] in TIERS, mid
        assert m["name"]["en"] and m["name"]["tr"], mid
        assert isinstance(m["sources"], list) and m["sources"], mid


def test_offer_playbook_names_only_catalogued_mechanisms():
    doc = load("behaviour/mechanisms.yaml")
    known = set(doc["mechanisms"])
    for ticket in ("high_ticket", "low_ticket"):
        for mid in doc["offer_playbook"][ticket]:
            assert mid in known, f"{ticket}: {mid}"


def test_myths_say_why():
    myths = (load("behaviour/mechanisms.yaml")["myths"] + [load("marketing/adoption.yaml")["myth"]]
             + load("behaviour/decision-science.yaml")["neuromyths"] + load("marketing/audience.yaml")["myths"])
    for m in myths:
        assert m["claim"] and m["why"]


def test_legal_rules_point_at_real_or_planned_checks():
    doc = load("legal/tr-advertising-2026.yaml")
    assert doc["primary_text_read"] is False and doc["status"] == "secondary"   # flip only after reading the Gazette
    rules = {**doc["rules"], **doc["platform"]}
    for rid, r in rules.items():
        assert r["rule"].strip(), rid
        assert isinstance(r["applies_to"], list), rid
        check = r["check"]
        assert check is None or check in CATALOGUE or check in PLANNED, f"{rid}: unknown check {check}"


def test_planned_and_built_checks_do_not_overlap():
    assert not set(PLANNED) & set(CATALOGUE)


def test_evidence_grades_are_stated_in_geo_findings():
    for fid, f in load("marketing/geo-seo.yaml")["findings"].items():
        assert f["evidence"] in {"measured", "vendor", "secondary", "guidance"}, fid
        assert f["source"], fid


def test_findings_state_a_claim_and_rules_are_text():
    sections = [load("marketing/audience.yaml")["findings"]]
    m = load("marketing/measurement.yaml")
    sections += [m["actuarial_evaluation"], m["shock_behaviour"]]
    for section in sections:
        for fid, f in section.items():
            assert isinstance(f.get("claim"), str) and len(f["claim"]) > 40, fid
            assert "rule" not in f or (isinstance(f["rule"], str) and f["rule"].strip()), fid
