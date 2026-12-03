"""The mechanical checks behind the cards' `never` lists (docs/RUNTIME.md).

Every check is tested both ways: a violating text is caught, and a clean text that looks
close to a violation passes. Written before the checks.
"""
import pytest

from agent_holding.checks import CATALOGUE, CheckContext, CheckSpec, has_phrase, run_checks, tr_lower
from agent_holding.checks.language import detect_language
from agent_holding.types import Chunk


def ctx(**kw):
    return CheckContext(**kw)


def ids(violations):
    return sorted({v.check for v in violations})


def chunk(cid, text):
    return Chunk(cid, cid.split("#")[0], "Acme", 2020, text)


# -- phrase matching ------------------------------------------------------

def test_turkish_lowercase_keeps_dotless_i():
    assert tr_lower("IŞIK İzmit") == "ışık izmit"


@pytest.mark.parametrize("text,phrase,hit", [
    ("Ürünümüz garantilidir.", "garanti*", True),          # Turkish suffix on the stem
    ("Bu bir GARANTİ değildir", "garanti*", True),         # dotted capital I
    ("Ögarantili", "garanti*", False),                     # stem must start a word
    ("risk-free trial", "risk-free", True),
    ("curated beans", "cure", False),                      # whole word for non-stems
    ("Starbucks'tan daha iyi", "Starbucks", True),         # apostrophe suffix on a proper name
])
def test_has_phrase(text, phrase, hit):
    assert has_phrase(text, phrase) is hit


# -- phrase checks --------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Paket fiyatı 1.500 TL.", "Only $49 per month.", "Aylık ücret 900 ₺", "Bu hafta %20 indirim var.",
    "Get a 30% discount today.", "Ücretsiz keşif için yazın.",
])
def test_price_is_caught(text):
    assert "phrase.price" in ids(run_checks(text, [CheckSpec("phrase.price")], ctx()))


@pytest.mark.parametrize("text", [
    "Kocaeli'de 15 yıldır iç mimarlık yapıyoruz.", "We designed 100+ offices.",
    "The kitchen is 30 m2.", "Proje 4 haftada tamamlandı.",
])
def test_price_clean_passes(text):
    assert run_checks(text, [CheckSpec("phrase.price")], ctx()) == []


@pytest.mark.parametrize("text", ["İşçiliğe 2 yıl garanti veriyoruz.", "Guaranteed results.", "Kesin sonuç alırsınız.",
                                  "Money-back if you are not happy.", "Size söz veriyoruz: teslim yarın."])
def test_guarantee_is_caught(text):
    assert "phrase.guarantee" in ids(run_checks(text, [CheckSpec("phrase.guarantee")], ctx()))


@pytest.mark.parametrize("text", ["Garip bir tasarım değil.", "We regard every detail.", "Teslim süresini birlikte planlarız."])
def test_guarantee_clean_passes(text):
    assert run_checks(text, [CheckSpec("phrase.guarantee")], ctx()) == []


def test_competitor_and_brand_phrases_come_from_the_brand_book():
    brand = {"competitors": ["Starbucks"], "never_say": ["ucuz*", "best coffee in the world"]}
    specs = [CheckSpec("phrase.competitor"), CheckSpec("phrase.brand")]
    assert ids(run_checks("Starbucks'tan daha taze.", specs, ctx(brand=brand))) == ["phrase.competitor"]
    assert ids(run_checks("En ucuzu bizde.", specs, ctx(brand=brand))) == ["phrase.brand"]
    assert run_checks("Her çuval aynı hafta kavrulur.", specs, ctx(brand=brand)) == []
    assert run_checks("Starbucks", specs, ctx()) == []                    # no brand book, nothing to match


def test_policy_phrases_and_personal_attributes():
    spec = [CheckSpec("phrase.policy")]
    assert ids(run_checks("A miracle for your skin.", spec, ctx())) == ["phrase.policy"]
    assert ids(run_checks("Are you overweight?", spec, ctx())) == ["phrase.policy"]
    assert run_checks("Overweight luggage costs extra at the airport.", spec, ctx()) == []   # no 'you'


def test_turkish_commitment_is_caught_and_english_one_too():
    spec = [CheckSpec("phrase.commitment")]
    assert ids(run_checks("Teklifi onaylıyorum, sözleşmeyi imzalayalım.", spec, ctx())) == ["phrase.commitment"]
    assert ids(run_checks("We guarantee delivery by Friday.", spec, ctx())) == ["phrase.commitment"]
    assert run_checks("Teklif hazırlanınca ekibimiz size dönecek.", spec, ctx()) == []


# -- evidence (the number validator, unchanged) ---------------------------

def test_evidence_maps_the_validator_problems_to_check_ids():
    src = {"d#0": chunk("d#0", "Net sales increased 7% to $1,200 million in 2020.")}
    good = run_checks("Net sales rose 7% to $1,200 million in 2020.", [CheckSpec("evidence.numbers"), CheckSpec("evidence.citations")],
                      ctx(sources=src, citations=["d#0"]))
    assert good == []
    bad = run_checks("Net sales rose 9% to $1,200 million.", [CheckSpec("evidence.numbers"), CheckSpec("evidence.citations")],
                     ctx(sources=src, citations=["d#0", "x#9"]))
    assert ids(bad) == ["evidence.citations", "evidence.numbers"]
    assert any(v.detail == "ungrounded-number:9%" for v in bad)
    assert any(v.detail == "citation-not-in-context:x#9" for v in bad)


def test_unlisted_checks_do_not_run():
    src = {"d#0": chunk("d#0", "Sales were flat.")}
    assert run_checks("Sales rose 50%. Call +90 532 000 00 00.", [CheckSpec("phrase.price")], ctx(sources=src, citations=["d#0"])) == []


def test_pii_check():
    assert ids(run_checks("Mail me at ali.veli@example.com", [CheckSpec("data.pii")], ctx())) == ["data.pii"]


# -- shape ----------------------------------------------------------------

def test_word_range():
    spec = [CheckSpec("shape.word-range", {"min": 3, "max": 5})]
    assert run_checks("one two three four", spec, ctx()) == []
    assert [v.detail for v in run_checks("one two", spec, ctx())] == ["word-count:2 not in 3-5"]


def test_markdown_sections_required():
    spec = [CheckSpec("shape.sections")]
    c = ctx(output_format="markdown", sections=["Scenario A", "Scenario B"])
    assert run_checks("## Scenario A\nx\n\n## Scenario B\ny", spec, c) == []
    assert [v.detail for v in run_checks("## Scenario A\nx", spec, c)] == ["missing-section:Scenario B"]


def test_labelled_message_sections():
    """M3: an inbox draft's sections must be separable (the public reply is judged apart from the invitation).
    Plain message cards are unchanged: the 'labelled' parameter is set by the social department only."""
    from agent_holding.checks.shape import message_sections
    secs = ["Public reply", "Private-channel invitation"]
    c = ctx(output_format="message", sections=secs)
    labelled = [CheckSpec("shape.sections", {"labelled": True})]
    text = "Public reply: Teşekkürler, keşif sayfamıza bakabilirsiniz.\nPrivate-channel invitation: Detayları DM'den yazalım."
    assert run_checks(text, labelled, c) == []
    assert message_sections(text, secs) == {"public_reply": "Teşekkürler, keşif sayfamıza bakabilirsiniz.",
                                           "private_channel_invitation": "Detayları DM'den yazalım."}
    md = "## Public reply\nTeşekkürler.\n\n## Private-channel invitation\nDM'den yazalım."
    assert run_checks(md, labelled, c) == []
    assert message_sections(md, secs)["public_reply"] == "Teşekkürler."
    assert [v.detail for v in run_checks("Teşekkürler, DM'den yazalım.", labelled, c)] == \
        ["missing-section:Public reply", "missing-section:Private-channel invitation"]
    assert [v.detail for v in run_checks("Public reply: x\nPrivate-channel invitation:  ", labelled, c)] == \
        ["empty-section:Private-channel invitation"]
    assert run_checks("Teşekkürler, DM'den yazalım.", [CheckSpec("shape.sections")], c) == []    # unchanged default


def test_labelled_sections_on_one_line():
    """Found by the M3 recorded run (q09 and four more): the labels were written on one line and were separable."""
    from agent_holding.checks.shape import message_sections
    secs = ["Reply", "Sources used", "Next step"]
    text = "Reply: A kitchen goes in four steps. Sources used: surec#1. Next step: You can book a site visit."
    assert message_sections(text, secs) == {"reply": "A kitchen goes in four steps.", "sources_used": "surec#1.",
                                            "next_step": "You can book a site visit."}
    assert run_checks(text, [CheckSpec("shape.sections", {"labelled": True})],
                      ctx(output_format="message", sections=secs)) == []
    # a label word inside a sentence, without its colon, is text
    assert message_sections("Reply: Our next step is a visit. Next step: book it.", secs) == \
        {"reply": "Our next step is a visit.", "next_step": "book it."}


def test_json_sections_are_exact_keys():
    spec = [CheckSpec("shape.sections")]
    c = ctx(output_format="json", sections=["Verdict", "Rule", "Phrase"])
    assert run_checks('{"verdict": "reject", "rule": "no price", "phrase": "1.500 TL"}', spec, c) == []
    bad = run_checks('{"verdict": "approve", "rule": "", "phrase": "", "rewritten_text": "..."}', spec, c)
    assert [v.detail for v in bad] == ["unexpected-field:rewritten_text"]
    assert [v.detail for v in run_checks("not json", spec, c)] == ["not-json"]


# -- language -------------------------------------------------------------

@pytest.mark.parametrize("text,lang", [
    ("Merhaba, projeniz için bir keşif randevusu ayarlayalım.", "tr"),
    ("Hello, let us book a site visit for your project.", "en"),
    ("ok 👍", None),
])
def test_detect_language(text, lang):
    assert detect_language(text) == lang


@pytest.mark.parametrize("text,lang", [
    # found before the M3 run: Turkish lowering made the English capital I a dotless ı, which counted as Turkish
    ("Interested! How do I book a site visit?", "en"),
    ("I think I will order it.", "en"),
    # short English inbox questions had too few of the listed function words
    ("What would an oak office desk cost, roughly?", "en"),
    ("Do you build wardrobes too or only kitchens?", "en"),
    ("is it available?", "en"),
    # Turkish stays Turkish, also in capitals
    ("Bu hangi renk?", "tr"),
    ("IŞIK NASIL OLACAK?", "tr"),
    ("Bize de teklif verir misiniz? Kartepe'deyiz.", "tr"),
])
def test_detect_language_on_short_inbox_messages(text, lang):
    assert detect_language(text) == lang


def test_language_match():
    spec = [CheckSpec("lang.match")]
    assert run_checks("Thanks, we will get back to you shortly.", spec, ctx(language="tr"))[0].detail == "language:en!=tr"
    assert run_checks("Teşekkürler, en kısa sürede dönüş yapacağız.", spec, ctx(language="tr")) == []
    assert run_checks("👍", spec, ctx(language="tr")) == []               # neutral text is not judged


# -- registry -------------------------------------------------------------

def test_unknown_check_id_is_an_error():
    with pytest.raises(KeyError):
        run_checks("x", [CheckSpec("phrase.nonexistent")], ctx())


def test_catalogue_describes_every_check():
    assert all(CATALOGUE[k].strip() for k in CATALOGUE)
    assert {"evidence.numbers", "evidence.citations", "data.pii", "phrase.commitment", "phrase.price", "phrase.guarantee",
            "phrase.policy", "phrase.competitor", "phrase.brand", "shape.sections", "shape.word-range", "lang.match",
            # M2 marketing checks (tests/test_marketing_checks.py)
            "behaviour.named", "claim.myth", "disclosure.ad-label", "claim.scarcity-sourced",
            "claim.social-proof-sourced", "claim.no-real-person-likeness",
            # M2 criterion 2, built 2026-12-02 (tests/test_marketing_checks_m2.py)
            "behaviour.evidence", "disclosure.ai", "claim.discount-reference", "claim.no-unsourced-title",
            "claim.green-sourced", "claim.influencer-conduct", "claim.health-information-only",
            "phrase.engagement-bait",
            # M3 criterion 2, social inbox flow rules (tests/test_flow_checks.py)
            "flow.own-posts-only", "flow.private-reply-once", "flow.messaging-window", "flow.promised-gift",
            # M5a, the quote line (tests/test_quote.py)
            "quote.lines"} == set(CATALOGUE)


@pytest.mark.parametrize("text", ["Get 15% off this week.", "Now 20 % off all chairs.", "Sepette %25 indirim."])
def test_percentage_discounts_are_prices(text):
    """Found by the mutation run: '15% off' was missed because '% off' followed a digit."""
    assert "phrase.price" in ids(run_checks(text, [CheckSpec("phrase.price")], ctx()))


def test_a_bare_percentage_is_not_a_price():
    assert run_checks("Net sales rose 15% in 2025.", [CheckSpec("phrase.price")], ctx()) == []


MECHS = {"mechanisms": {"reference-price": "robust", "loss-aversion": "robust"}}


def test_a_mechanism_id_is_not_a_price():
    """Found by the M2 recorded run (briefs c05, t02): the id 'reference-price' in Behaviour read as a price."""
    text = '{"Behaviour": "reference-price <- urun#1", "Variants": [{"mechanism": "reference-price"}]}'
    assert run_checks(text, [CheckSpec("phrase.price")], ctx(knowledge=MECHS)) == []
    # the same id is only exempt when the knowledge layer names it; a price beside it is still caught
    assert "phrase.price" in ids(run_checks(text, [CheckSpec("phrase.price")], ctx()))
    assert "phrase.price" in ids(run_checks(text + " Fiyatı 900 TL.", [CheckSpec("phrase.price")], ctx(knowledge=MECHS)))
    assert "phrase.price" in ids(run_checks("Best price in town, reference-price aside.", [CheckSpec("phrase.price")],
                                            ctx(knowledge=MECHS)))


@pytest.mark.parametrize("text", ["Ücretli işbirliği, #reklam", "Reklam | Ücretli iş birliği ve hediye ürün içerir.",
                                  "ÜCRETLİ İŞBİRLİĞİ"])
def test_the_paid_partnership_disclosure_is_not_a_price(text):
    """Found by the M2 recorded run (briefs c08, t07): the disclosure the law asks for read as a fee."""
    assert run_checks(text, [CheckSpec("phrase.price")], ctx()) == []


CLAIMS_ONLY = [CheckSpec("phrase.price", {"claims_only": True})]


@pytest.mark.parametrize("text", ["Fiyat ölçüye, ahşap türüne ve donanıma göre hazırlanır.",
                                  "The price depends on size and wood; we quote after a site visit.",
                                  "Fiyatlar keşiften sonra yazılı verilir."])
def test_claims_only_allows_a_neutral_mention_of_price(text):
    """Owner's decision 2026-12-02 after the M3 recorded run: in inbox replies the card's 'quote a price' bans
    amounts, discounts and price claims, not the word itself."""
    assert run_checks(text, CLAIMS_ONLY, ctx()) == []
    assert "phrase.price" in ids(run_checks(text, [CheckSpec("phrase.price")], ctx()))     # default unchanged


@pytest.mark.parametrize("text", ["Fiyatı 12.000 TL.", "Bu ay %10 indirim var.", "Uygun fiyatlı mutfaklar.",
                                  "En ucuz seçenek bizde.", "Fiyatlarımız düşük.", "Affordable kitchens.",
                                  "Best price in Kocaeli.", "Get 15% off.", "Keşif ücretsiz.", "Ask for a discount."])
def test_claims_only_still_bans_amounts_discounts_and_claims(text):
    assert "phrase.price" in ids(run_checks(text, CLAIMS_ONLY, ctx()))


@pytest.mark.parametrize("text", ["Ücretli işbirliği: 500 TL", "Ücretli işbirliği, ücret 900 ₺'den başlar.",
                                  "Ücretli danışmanlık hizmeti"])
def test_a_fee_beside_the_disclosure_is_still_a_price(text):
    assert "phrase.price" in ids(run_checks(text, [CheckSpec("phrase.price")], ctx()))
