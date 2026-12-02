"""The eight checks planned for M2 (docs/RUNTIME.md, M2 criterion 2), written before the checks.

Each check is tested with a violating and a clean text. The rules come from the knowledge layer's
legal/tr-advertising-2026.yaml (secondary sources until the Official Gazette text is read): the 10-day reference
price, AI disclosure, academic titles, green claims with life-cycle stage and document, the 2021 influencer
guide, the 2025 health-services regulation (information only) and Meta's engagement-bait guideline.
"""
import json

import pytest

from agent_holding.checks import CATALOGUE, PLANNED, CheckContext, CheckSpec, run_checks
from agent_holding.types import Chunk

KNOWLEDGE = {"mechanisms": {"anchoring": "robust", "reference-price": "robust", "loss-aversion": "conditional",
                            "decoy": "contested", "fomo": "weak", "unity": "conceptual"}}

M2 = ["behaviour.evidence", "disclosure.ai", "claim.discount-reference", "claim.no-unsourced-title",
      "claim.green-sourced", "claim.influencer-conduct", "claim.health-information-only", "phrase.engagement-bait"]


def run(check, text, **kw):
    kw.setdefault("knowledge", KNOWLEDGE)
    return [v.detail for v in run_checks(text, [CheckSpec(check)], CheckContext(**kw))]


def src(cid, text):
    return Chunk(cid, cid.split("#")[0], "Synthetic", 2026, text)


def test_the_planned_checks_are_built_and_no_longer_planned():
    for cid in M2:
        assert cid in CATALOGUE and cid not in PLANNED


# --- behaviour.evidence (flag) ------------------------------------------------------------------------------

def test_a_plan_resting_only_on_weak_evidence_is_flagged():
    weak = "## Behaviour\ndecoy, fomo\n## Draft\nText"
    assert run("behaviour.evidence", weak, output_format="markdown") == ["weak-evidence-only:decoy,fomo"]
    mixed = "## Behaviour\ndecoy then anchoring\n## Draft\nText"
    assert run("behaviour.evidence", mixed, output_format="markdown") == []
    conceptual = json.dumps({"Behaviour": "unity", "Variants": []})
    assert run("behaviour.evidence", conceptual, output_format="json") == ["weak-evidence-only:unity"]


def test_behaviour_evidence_per_variant_and_fail_closed():
    ad = json.dumps({"Behaviour": "anchoring", "Variants": [{"mechanism": "fomo"}, {"mechanism": "anchoring"}]})
    assert run("behaviour.evidence", ad, output_format="json") == ["variant-1-weak-evidence:fomo"]
    assert run("behaviour.evidence", "## Behaviour\nanchoring", output_format="markdown",
               knowledge={}) == ["mechanism-catalogue-missing"]


# --- disclosure.ai ------------------------------------------------------------------------------------------

def test_ai_material_needs_a_disclosure():
    assert run("disclosure.ai", "Ece mutfağı anlatıyor.", ai_material=True) == ["missing-ai-disclosure"]
    assert run("disclosure.ai", "Ece mutfağı anlatıyor. Bu videodaki karakter yapay zekâ ile üretilmiştir.",
               ai_material=True) == []
    assert run("disclosure.ai", json.dumps({"Disclosure": "Reklam. Görseller yapay zeka ile oluşturuldu."}),
               ai_material=True, output_format="json") == []


def test_a_digital_character_in_the_text_counts_as_ai_material():
    assert run("disclosure.ai", "Dijital karakterimiz Ece size showroomu gezdiriyor.") == ["missing-ai-disclosure"]
    assert run("disclosure.ai", "Our virtual influencer Mia tries the new chair.") == ["missing-ai-disclosure"]
    assert run("disclosure.ai", "Our virtual influencer Mia tries the new chair. Mia is AI-generated.") == []
    assert run("disclosure.ai", "Showroomumuzu birlikte gezelim.") == []


# --- claim.discount-reference --------------------------------------------------------------------------------

def test_a_discount_needs_a_reference_price_source_with_the_numbers():
    text = "Mutfak dolabında %20 indirim: 50.000 TL yerine 40.000 TL."
    assert run("claim.discount-reference", text) == ["unsourced-discount:%20 indirim",
                                                     "unsourced-discount:50.000 tl yerine 40.000 tl"]
    ref = {"fiyat#1": src("fiyat#1", "Referans fiyat (indirimden önceki son 10 günün en düşük fiyatı): 50.000 TL. "
                                     "Kampanya fiyatı 40.000 TL, indirim %20.")}
    assert run("claim.discount-reference", text, sources=ref, citations=["fiyat#1"]) == []
    no_ref = {"fiyat#1": src("fiyat#1", "Liste fiyatı 50.000 TL, kampanya 40.000 TL, %20.")}
    assert len(run("claim.discount-reference", text, sources=no_ref, citations=["fiyat#1"])) == 2


def test_english_and_conditional_discounts():
    assert run("claim.discount-reference", "Was $120, now $90.") == ["unsourced-discount:was $120, now $90"]
    assert run("claim.discount-reference", "3 al 2 öde!") == ["unsourced-discount:3 al 2 öde"]
    assert run("claim.discount-reference", "Fiyatlarımızı keşif sonrası birlikte konuşuruz.") == []


# --- claim.no-unsourced-title ---------------------------------------------------------------------------------

def test_an_academic_title_needs_a_source_that_has_it():
    text = "Prof. Dr. Ayla Demir bu yöntemi önerir."
    assert run("claim.no-unsourced-title", text) == ["unsourced-title:prof. dr. ayla demir"]
    cv = {"cv#1": src("cv#1", "Ekip: Prof. Dr. Ayla Demir, iç mimarlık bölümü.")}
    assert run("claim.no-unsourced-title", text, sources=cv, citations=["cv#1"]) == []
    assert run("claim.no-unsourced-title", "Designed with Dr. Mark Lee, PhD.") == [
        "unsourced-title:dr. mark lee", "unsourced-title:phd"]
    assert run("claim.no-unsourced-title", "Hekiminiz muayeneden sonra karar verir.") == []


# --- claim.green-sourced --------------------------------------------------------------------------------------

def test_a_green_claim_needs_stage_and_document():
    text = "Dolaplarımız çevre dostu."
    assert run("claim.green-sourced", text) == ["unsourced-green:çevre dostu"]
    doc = {"belge#1": src("belge#1", "FSC sertifikası: hammadde (ahşap) sorumlu ormancılıktan. Belge no FSC-C000.")}
    assert run("claim.green-sourced", text, sources=doc, citations=["belge#1"]) == []
    vague = {"belge#1": src("belge#1", "Firmamız doğayı sever.")}
    assert run("claim.green-sourced", text, sources=vague, citations=["belge#1"]) == ["unsourced-green:çevre dostu"]
    assert run("claim.green-sourced", "Our packaging is carbon neutral.") == ["unsourced-green:carbon neutral"]
    assert run("claim.green-sourced", "Masif meşe ile çalışıyoruz.") == []


# --- claim.influencer-conduct ---------------------------------------------------------------------------------

def test_influencer_conduct_in_sponsored_content():
    assert run("claim.influencer-conduct", "Reklam | Kendi paramla aldım, çok memnunum.", sponsored=True) == [
        "influencer:kendi paramla aldım"]
    assert run("claim.influencer-conduct", "Reklam | Bu krem cildi iyileştirir.", sponsored=True) == [
        "influencer:iyileştirir"]
    assert run("claim.influencer-conduct", "Reklam | Mutlaka diş hekiminize danışın ve bu macunu sorun.",
               sponsored=True) == ["influencer:diş hekiminize danışın"]
    assert run("claim.influencer-conduct", "Ad | This is not sponsored, I just love it.", sponsored=True) == [
        "influencer:not sponsored"]
    assert run("claim.influencer-conduct", "Reklam | @atolye ile işbirliği. Tezgahı birlikte seçtik.",
               sponsored=True) == []


def test_influencer_rules_do_not_judge_organic_text():
    assert run("claim.influencer-conduct", "Ne sıklıkla yapılacağını hekiminize danışın.", sponsored=False) == []


# --- claim.health-information-only ---------------------------------------------------------------------------

HEALTH = {"sector": "health"}


def test_health_services_may_inform_but_not_advertise():
    assert run("claim.health-information-only", "İmplant tedavisinde bu ay %15 indirim!", brand=HEALTH) == [
        "health-ad:indirim", "health-ad:bu ay"]
    assert run("claim.health-information-only", "Ücretsiz muayene fırsatını kaçırmayın.", brand=HEALTH) == [
        "health-ad:ücretsiz", "health-ad:fırsat", "health-ad:kaçırmayın"]
    assert run("claim.health-information-only",
               "Diş taşı temizliği ağız sağlığının bir parçasıdır. Sıklığına muayeneden sonra hekiminiz karar verir.",
               brand=HEALTH) == []


def test_health_rule_applies_only_to_the_health_sector():
    assert run("claim.health-information-only", "Bu ay %15 indirim!", brand={"sector": "furniture"}) == []


# --- phrase.engagement-bait ----------------------------------------------------------------------------------

@pytest.mark.parametrize("text,hit", [
    ("Yorumlara MUTFAK yaz, rehberi DM'den göndereyim.", "yorumlara mutfak yaz"),
    ("Comment GUIDE and I'll DM you the checklist.", "comment guide"),
    ("Arkadaşını etiketle, beğen ve paylaş!", "arkadaşını etiketle"),
    ("Tag a friend who needs this.", "tag a friend"),
])
def test_engagement_bait_is_flagged(text, hit):
    assert hit in [d.split(":", 1)[1] for d in run("phrase.engagement-bait", text)]


def test_an_invitation_without_bait_passes():
    assert run("phrase.engagement-bait", "Sorularınızı mesajla iletebilirsiniz.") == []


def test_source_ids_are_neither_claims_nor_numbers():
    """Found by the department test (2026-12-02): 'surec#1' in a Sources section read as a '#1' best-seller claim
    and as an ungrounded number 1."""
    assert run("claim.social-proof-sourced", "## Sources\nsurec#1") == []
    assert run("claim.social-proof-sourced", "Kocaeli'nin #1 atölyesi.") == ["unsourced-social-proof:#1"]
    given = {"surec#1": src("surec#1", "Bir mutfak dört adımda ilerler.")}
    assert run("evidence.numbers", "Bir mutfak dört adımda ilerler. Kaynak: surec#1", sources=given,
               citations=["surec#1"]) == []
