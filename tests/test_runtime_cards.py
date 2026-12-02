"""The runtime file from qanatone-agents: loaded only as recorded, every never item resolved, checks real."""
import shutil

import pytest
import yaml

from agent_holding.checks import CATALOGUE, PLANNED
from agent_holding.runtime import CardFileError, load_runtime
from agent_holding.runtime.cards import CONFIG

RT = load_runtime()


def test_all_39_cards_load_from_the_recorded_copy():
    assert len(RT.cards) == 39 and len(RT.commit) == 40
    assert {"human_ops"} <= set(RT.humans)


def test_a_hand_edit_is_refused(tmp_path):
    shutil.copy(CONFIG / "runtime.source.json", tmp_path / "runtime.source.json")
    text = (CONFIG / "runtime.yaml").read_text(encoding="utf-8").replace("approve_text: A", "approve_text: B")
    (tmp_path / "runtime.yaml").write_text(text, encoding="utf-8", newline="\n")
    with pytest.raises(CardFileError, match="sha256"):
        load_runtime(tmp_path / "runtime.yaml")


def test_an_unknown_check_is_refused(tmp_path):
    doc = yaml.safe_load((CONFIG / "runtime.yaml").read_text(encoding="utf-8"))
    doc["agents"]["brand-guard"]["never"][1]["checks"].append("phrase.prize")
    (tmp_path / "runtime.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8", newline="\n")
    import hashlib, json
    sha = hashlib.sha256((tmp_path / "runtime.yaml").read_bytes()).hexdigest()
    (tmp_path / "runtime.source.json").write_text(json.dumps({"commit": "x" * 40, "sha256": sha}), encoding="utf-8")
    with pytest.raises(CardFileError, match="phrase.prize"):
        load_runtime(tmp_path / "runtime.yaml")


def test_check_ids_in_qanatone_agents_match_this_repository():
    doc = yaml.safe_load((CONFIG / "runtime.yaml").read_text(encoding="utf-8"))
    assert set(doc["check_ids"]["built"]) == set(CATALOGUE)
    assert set(doc["check_ids"]["planned"]) == set(PLANNED)


def test_brand_guard_checks_prices_in_the_text_it_reviews_not_in_its_own_verdict():
    card = RT.cards["brand-guard"]
    assert {c.id for c in card.checks()} == {"shape.sections"}             # its verdict quotes the phrase
    assert {c.id for c in card.subject_checks()} == {"phrase.price", "phrase.guarantee"}
    assert not any(a.startswith(("rewrite", "edit_text")) for a in card.actions)


def test_evidence_rules_become_checks():
    for card in RT.cards.values():
        ids = {c.id for c in card.checks()}
        assert ("evidence.citations" in ids) == card.requires_source, card.id
        assert ("evidence.numbers" in ids) == (card.numbers == "from_sources_only"), card.id


def test_coverage_is_reported_and_adds_up():
    cov = RT.coverage()
    assert cov["items"] == cov["code"] + cov["code_and_review"] + cov["planned_check"] + cov["review"] == 116
    assert cov == {"items": 116, "code": 86, "code_and_review": 7, "planned_check": 8, "review": 15}


def test_authority_view_feeds_the_gate():
    from agent_holding.holding import AuditLog, AuthorityGate
    g = AuthorityGate(RT.authority(), AuditLog())
    assert g.level("brand-guard", "approve_text") == "A" and g.level("brand-guard", "rewrite_text") is None


def test_coverage_command_prints_the_report(capsys):
    from agent_holding.cli import main
    assert main(["coverage"]) == 0
    out = capsys.readouterr().out
    assert "116 never items" in out and "86 by code" in out and "15 left to review" in out
    assert "brand-guard" in out and RT.commit[:12] in out


def test_coverage_command_lists_review_items_with_reasons(capsys):
    from agent_holding.cli import main
    main(["coverage", "--review"])
    out = capsys.readouterr().out
    assert "offer a slot that is not free in the calendar" in out and "calendar's free/busy" in out
