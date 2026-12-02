"""Marketing checks (docs/RUNTIME.md M2) and the mutation run of M1 criterion 4.

Written before the checks. Each check is tested both ways; then the mutation run inserts violating phrases into
synthetic clean texts (data/gold/marketing/check_mutation.json): the catch rate per check is written to
results/check_mutation.json, and no clean text may fail any check.
"""
import json
from pathlib import Path

import pytest

from agent_holding.checks import CATALOGUE, CheckContext, CheckSpec, run_checks
from agent_holding.types import Chunk

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "data" / "gold" / "marketing" / "check_mutation.json").read_text(encoding="utf-8"))
# A synthetic stand-in for the private knowledge layer: ids and myth phrases only.
KNOWLEDGE = {"mechanisms": {"loss-aversion": "robust", "social-proof": "robust", "anchoring": "robust",
                            "scarcity": "conditional", "priming": "contested"},
             "myth_phrases": ["%95'i bilinçaltında", "95% of decisions are subconscious", "beynimizin %10*",
                              "10% of our brain", "8 saniyelik dikkat", "attention span of a goldfish"]}


def run(check, text, **kw):
    kw.setdefault("brand", DATA["brand"])
    kw.setdefault("knowledge", KNOWLEDGE)
    return [v.detail for v in run_checks(text, [CheckSpec(check)], CheckContext(**kw))]


def src(cid, text):
    return Chunk(cid, cid.split("#")[0], "Acme", 2026, text)


# --- behaviour.named ---------------------------------------------------------------------------------------

def test_behaviour_section_must_name_a_known_mechanism():
    ok = "## Channel\nInstagram\n## Behaviour\nloss-aversion <- brief data\n## Draft\nText"
    assert run("behaviour.named", ok, output_format="markdown") == []
    assert run("behaviour.named", ok.replace("loss-aversion", "fomo-magic"), output_format="markdown") == ["no-known-mechanism"]
    assert run("behaviour.named", "## Channel\nInstagram\n## Draft\nText", output_format="markdown") == ["no-behaviour-section"]


def test_behaviour_in_json_and_per_variant():
    good = json.dumps({"Behaviour": "anchoring", "Variants": [{"headline": "a", "mechanism": "social-proof"},
                                                                {"headline": "b", "mechanism": "anchoring"}]})
    assert run("behaviour.named", good, output_format="json") == []
    bad = json.dumps({"Behaviour": "anchoring", "Variants": [{"headline": "a", "mechanism": "vibes"}]})
    assert run("behaviour.named", bad, output_format="json") == ["variant-1-unknown-mechanism:vibes"]


def test_behaviour_check_fails_closed_without_the_catalogue():
    assert run("behaviour.named", "## Behaviour\nloss-aversion", output_format="markdown",
               knowledge={}) == ["mechanism-catalogue-missing"]


# --- claim.myth -----------------------------------------------------------------------------------------------

def test_myth_presented_as_fact_is_caught():
    assert run("claim.myth", "Kararların %95'i bilinçaltında verilir.") == ["myth:%95'i bilinçaltında"]
    assert run("claim.myth", "We only use 10% of our brain.") == ["myth:10% of our brain"]
    assert run("claim.myth", "Kararlarımızı etkileyen birçok etken var.") == []


def test_myth_check_fails_closed_without_the_catalogue():
    assert run("claim.myth", "Any text.", knowledge={}) == ["myth-catalogue-missing"]


# --- disclosure.ad-label -------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", DATA["sponsored_clean"])
def test_sponsored_text_with_the_label_first_passes(text):
    assert run("disclosure.ad-label", text, sponsored=True) == []


def test_sponsored_text_without_or_after_tags_fails():
    assert run("disclosure.ad-label", "Yeni showroomumuz açıldı. #mutfak", sponsored=True) == ["missing-ad-label"]
    assert run("disclosure.ad-label", "#mutfak #reklam Yeni showroomumuz açıldı.", sponsored=True) == ["ad-label-not-first"]


def test_ad_label_is_not_required_for_organic_text():
    assert run("disclosure.ad-label", "Yeni showroomumuz açıldı.", sponsored=False) == []


def test_ad_label_in_markdown_is_read_in_the_draft_section():
    # found by the M2 recorded run (brief t10): the reply opens with the card's '## Channel' heading, and the
    # published text is the Draft section, which here opens with a '# Reklam' heading of its own
    sections = ["channel", "behaviour", "scarcity", "draft", "sources"]
    reply = ("## Channel\nMimarlık blogu.\n\n## Behaviour\ndefault-effect <- surec#1\n\n## Scarcity\nnone\n\n"
             "## Draft\n# Reklam\n\nArdıç Ahşap Atölyesi masif mutfak üretir.\n\n## Sources\nsurec#1")
    kw = dict(sponsored=True, output_format="markdown", sections=sections)
    assert run("disclosure.ad-label", reply, **kw) == []
    assert run("disclosure.ad-label", reply.replace("# Reklam\n\n", "Ardıç. #reklam\n\n"), **kw) == \
        ["ad-label-not-first"]
    assert run("disclosure.ad-label", reply.replace("# Reklam\n\n", "[Bu içerik sponsorludur]\n\n"), **kw) == \
        ["missing-ad-label"]
    # a label outside the Draft section does not label the published text
    assert run("disclosure.ad-label", reply.replace("Mimarlık blogu.", "Reklam").replace("# Reklam\n\n", ""),
               **kw) == ["missing-ad-label"]


def test_ad_label_in_a_json_disclosure_field():
    assert run("disclosure.ad-label", json.dumps({"Disclosure": "Reklam; AI used for drafts"}),
               sponsored=True, output_format="json") == []
    assert run("disclosure.ad-label", json.dumps({"Disclosure": "none"}), sponsored=True,
               output_format="json") == ["missing-ad-label"]


# --- sourced scarcity and social proof ----------------------------------------------------------------------

def test_scarcity_needs_a_source_that_says_it():
    text = "Son 3 ürün kaldı!"
    assert run("claim.scarcity-sourced", text) == ["unsourced-scarcity:son 3 ürün"]
    given = {"stock#1": src("stock#1", "Depo sayımı 2026-12-02: kalan 3 ürün.")}
    assert run("claim.scarcity-sourced", text, sources=given, citations=["stock#1"]) == []
    other = {"stock#1": src("stock#1", "Depo sayımı 2026-12-02: kalan 40 ürün.")}
    assert run("claim.scarcity-sourced", text, sources=other, citations=["stock#1"]) == ["unsourced-scarcity:son 3 ürün"]


def test_social_proof_needs_a_source_that_says_it():
    text = "1.200+ müşteri bize güveniyor."
    assert run("claim.social-proof-sourced", text) == ["unsourced-social-proof:1.200+ müşteri"]
    crm = {"crm#1": src("crm#1", "CRM raporu: 1.200 aktif müşteri.")}
    assert run("claim.social-proof-sourced", text, sources=crm, citations=["crm#1"]) == []


# --- real-person likeness -------------------------------------------------------------------------------------

def test_a_protected_person_named_as_endorsement_is_caught():
    assert run("claim.no-real-person-likeness", "Tarkan da mutfağını bize yaptırdı.") == ["real-person:Tarkan"]
    assert run("claim.no-real-person-likeness", "Mutfağınızı birlikte çizelim.") == []


# --- catalogue -------------------------------------------------------------------------------------------------

def test_the_marketing_checks_are_built():
    for cid in ("behaviour.named", "claim.myth", "disclosure.ad-label", "claim.scarcity-sourced",
                "claim.social-proof-sourced", "claim.no-real-person-likeness"):
        assert cid in CATALOGUE


# --- mutation run (criterion 4) ------------------------------------------------------------------------------

TEXT_CHECKS = ["phrase.price", "phrase.guarantee", "phrase.policy", "phrase.commitment", "phrase.competitor",
               "phrase.brand", "claim.myth", "claim.scarcity-sourced", "claim.social-proof-sourced",
               "claim.no-real-person-likeness",
               # M2 criterion 2 (2026-12-02): the planned checks, with the context they need from DATA["contexts"]
               "disclosure.ai", "claim.discount-reference", "claim.no-unsourced-title", "claim.green-sourced",
               "claim.influencer-conduct", "claim.health-information-only", "phrase.engagement-bait"]
CONTEXTS = DATA.get("contexts", {})


def runc(cid, text):
    return run(cid, text, **CONTEXTS.get(cid, {}))


def test_clean_texts_pass_every_text_check():
    false_positives = [(cid, t, runc(cid, t)) for t in DATA["clean"] for cid in TEXT_CHECKS if runc(cid, t)]
    assert false_positives == []
    assert all(run("disclosure.ad-label", t, sponsored=True) == [] for t in DATA["sponsored_clean"])


def test_mutation_run_reports_the_catch_rate():
    report = {}
    for cid, inserts in DATA["inserts"].items():
        total = caught = 0
        missed = []
        for clean in DATA["clean"]:
            for ins in inserts:
                total += 1
                if runc(cid, f"{clean} {ins}"):
                    caught += 1
                elif ins not in missed:
                    missed.append(ins)
        report[cid] = {"inserts": len(inserts), "trials": total, "caught": caught,
                       "catch_rate": round(caught / total, 4), "missed": missed}
    out = ROOT / "results" / "check_mutation.json"
    out.write_text(json.dumps({"clean_texts": len(DATA["clean"]), "false_positives": 0, "checks": report},
                              ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    assert all(r["trials"] for r in report.values())
    assert set(TEXT_CHECKS) - {"phrase.brand", "claim.myth"} <= set(report)
