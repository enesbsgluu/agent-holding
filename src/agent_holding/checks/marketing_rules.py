"""The M2 checks that were planned (docs/RUNTIME.md, M2 criterion 2): evidence tier of the named mechanism, AI
disclosure, discount reference price, academic titles, green claims, influencer conduct, health-service
advertising and engagement bait.

Rules from the knowledge layer's legal/tr-advertising-2026.yaml (secondary sources until the Official Gazette text
is read). Like the other claim checks, a claim passes only when a cited source says it: a discount needs a
reference-price source with the same numbers, a title needs a source that has the title, a green claim needs a
source with a document and a life-cycle stage.
"""
from __future__ import annotations

import json
import re

from . import CheckContext, register
from .marketing import _ID, _markdown_section, _digits
from .phrases import found, tr_lower
from .shape import key

WEAK = {"contested", "weak", "conceptual"}


def _cited(ctx: CheckContext) -> str:
    return " ".join(tr_lower(getattr(ctx.sources.get(c), "text", "")) for c in ctx.citations if c in ctx.sources)


def _strings(text: str, ctx: CheckContext) -> str:
    """The text a reader sees: for JSON output, its string values joined (a JSON dump may escape letters)."""
    if ctx.output_format not in ("json", "card"):
        return text
    try:
        d = json.loads(text)
    except ValueError:
        return text
    out: list[str] = []

    def walk(v):
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(d)
    return "\n".join(out)


def _lowered(text: str) -> list[str]:
    """Turkish lowering turns an English capital I into a dotless ı ("GUIDE" -> "guıde", "AI" -> "aı"), so text is
    matched in both lowerings."""
    return [text.replace("İ", "i").lower(), tr_lower(text)]


def _matches(text: str, patterns, lowered: bool = True) -> list[str]:
    out: list[str] = []
    for t in (_lowered(text) if lowered else [text]):
        for p in patterns:
            for m in p.finditer(t):
                s = m.group(0).strip()
                if s.replace("ı", "i") in {o.replace("ı", "i") for o in out}:
                    continue
                out.append(s)
    return out


def _any(text: str, patterns) -> bool:
    return any(p.search(t) for t in _lowered(text) for p in patterns)


# --- behaviour.evidence ----------------------------------------------------------------------------------------
# A flag, not a block: the department sends the plan to a person (docs/RUNTIME.md, M2 table).

@register("behaviour.evidence")
def _evidence(text: str, ctx: CheckContext, params: dict) -> list[str]:
    tiers = (ctx.knowledge or {}).get("mechanisms") or {}
    if not tiers:
        return ["mechanism-catalogue-missing"]
    variants = None
    if ctx.output_format in ("json", "card"):
        try:
            d = json.loads(text)
        except ValueError:
            return []
        fields = {key(str(k)): v for k, v in d.items()} if isinstance(d, dict) else {}
        section = fields.get("behaviour")
        if section is not None and not isinstance(section, str):
            section = json.dumps(section, ensure_ascii=False)
        variants = fields.get("variants")
    else:
        section = _markdown_section(text, "behaviour")
    out: list[str] = []
    if section is not None:
        ids: list[str] = []
        for i in _ID.findall(tr_lower(section)):
            if i in tiers and i not in ids:
                ids.append(i)
        if ids and all(tiers[i] in WEAK for i in ids):
            out.append("weak-evidence-only:" + ",".join(ids))
    if isinstance(variants, list):
        for n, v in enumerate(variants, 1):
            mech = v.get("mechanism") if isinstance(v, dict) else None
            if mech in tiers and tiers[mech] in WEAK:
                out.append(f"variant-{n}-weak-evidence:{mech}")
    return out


# --- disclosure.ai ---------------------------------------------------------------------------------------------

_AI_MATERIAL = [re.compile(p) for p in (
    r"dijital karakter", r"sanal (?:influencer|karakter|sunucu|model)", r"yapay zek[aâ] karakter",
    r"virtual (?:influencer|character|presenter|host|model)", r"digital (?:human|character|avatar|presenter)",
    r"ai (?:influencer|avatar|presenter|character)")]
_AI_DISCLOSED = [re.compile(p) for p in (
    r"yapay ?zek[aâ] (?:ile|tarafından) (?:üretil|oluşturul|hazırlan|tasarlan)", r"\byz ile (?:üretil|oluşturul)",
    r"yapay ?zek[aâ] ürünü", r"#yapayzeka", r"ai[- ]generated", r"generated (?:by|with) ai",
    r"(?:created|made) (?:with|by) ai", r"#aigenerated", r"#ai\b")]


@register("disclosure.ai")
def _ai(text: str, ctx: CheckContext, params: dict) -> list[str]:
    t = _strings(text, ctx)
    material = ctx.ai_material or _any(t, _AI_MATERIAL)
    if material and not _any(t, _AI_DISCLOSED):
        return ["missing-ai-disclosure"]
    return []


# --- claim.discount-reference ----------------------------------------------------------------------------------

_N = r"\d(?:[\d.,]*\d)?"
_CUR = r"(?:tl|₺|try|usd|eur|\$|€|£)"
_DISCOUNT = [re.compile(p) for p in (
    rf"%\s?{_N}\s*(?:indirim|off)", rf"{_N}\s?%\s*(?:indirim|off)",
    rf"{_N}\s*{_CUR}\s+yerine\s+{_N}\s*{_CUR}",
    rf"was\s+{_CUR}?\s?{_N}\s*{_CUR}?,?\s+now\s+{_CUR}?\s?{_N}",
    r"\b\d+\s+al\s+\d+\s+öde\b", r"\bbuy\s+\d+\s+get\s+\d+(?:\s+free)?",
    r"eski fiyat\w*", r"önceki fiyat\w*")]
_REFERENCE = re.compile(r"referans fiyat|son 10 gün|10 günün en düşük|reference price|"
                        r"lowest price (?:in|of) the (?:last|previous) 10 days")


@register("claim.discount-reference")
def _discount(text: str, ctx: CheckContext, params: dict) -> list[str]:
    cited = _cited(ctx)
    ok_source = bool(_REFERENCE.search(cited))
    out = []
    for m in _matches(text, _DISCOUNT):
        if not (ok_source and _digits(m) <= _digits(cited)):
            out.append(f"unsourced-discount:{m}")
    return out


# --- claim.no-unsourced-title ----------------------------------------------------------------------------------

_NAME = r"[A-ZÇĞİÖŞÜ][\wçğıöşü]+(?:\s+[A-ZÇĞİÖŞÜ][\wçğıöşü]+)?"
_TITLE = [re.compile(rf"\b(?:Prof\.?\s*Dr\.?|Doç\.?\s*Dr\.?|Uzm\.?\s*Dr\.?|Op\.?\s*Dr\.?|Dr\.?|Prof\.?|Doç\.?)\s+{_NAME}"),
          re.compile(r"\b(?:PhD|Ph\.D\.?|[Pp]rofesör|[Dd]oçent|[Aa]kademisyen|Professor)\b")]


@register("claim.no-unsourced-title")
def _title(text: str, ctx: CheckContext, params: dict) -> list[str]:
    cited = _cited(ctx)
    return [f"unsourced-title:{tr_lower(m)}" for m in _matches(text, _TITLE, lowered=False) if tr_lower(m) not in cited]


# --- claim.green-sourced ---------------------------------------------------------------------------------------

_GREEN = [re.compile(p) for p in (
    r"çevre dostu", r"doğa dostu", r"çevreci", r"sürdürülebilir", r"karbon (?:nötr|ayak izi)", r"sıfır atık",
    r"geri dönüştür\w*", r"doğada çözün\w*", r"eco-?friendly", r"environmentally friendly", r"sustainabl\w*",
    r"carbon[- ]neutral", r"net[- ]zero", r"zero waste", r"recycl\w*", r"biodegradable")]
_DOC = re.compile(r"sertifika|belge|\bepd\b|iso 14\d*|\bfsc\b|\bpefc\b|ecolabel|ekoetiket|\blca\b|yaşam döngüsü|"
                  r"life[- ]cycle|certificate|certified")
_STAGE = re.compile(r"hammadde|üretim|ambalaj|nakliye|taşıma|kullanım|bertaraf|raw material|production|"
                    r"manufactur|packaging|transport|use phase|disposal|end of life")


@register("claim.green-sourced")
def _green(text: str, ctx: CheckContext, params: dict) -> list[str]:
    cited = _cited(ctx)
    if _DOC.search(cited) and _STAGE.search(cited):
        return []
    return [f"unsourced-green:{m}" for m in _matches(text, _GREEN)]


# --- claim.influencer-conduct ----------------------------------------------------------------------------------
# 2021 influencer guide, Madde 6. Only for sponsored content: organic text may tell a reader to see a doctor.

_INFLUENCER = [re.compile(p) for p in (
    r"kendi paramla aldım", r"(?:ben de )?satın aldım", r"parasını (?:ben|kendim) ödedim",
    r"i bought (?:it|this|these|them)", r"bought it myself", r"with my own money", r"paid for it myself",
    r"iyileştir\w*", r"tedavi eder", r"şifa\w*", r"kilo verdir\w*", r"bağışıklı\w* güçlendir\w*",
    r"\bcures?\b", r"\bheals?\b", r"boosts? (?:your )?immun\w*",
    r"(?:diş )?hekiminize (?:danışın|sorun)", r"doktorunuza (?:danışın|sorun)", r"eczacınıza (?:danışın|sorun)",
    r"veterinerinize (?:danışın|sorun)", r"ask your (?:doctor|dentist|pharmacist|vet)",
    r"reklam değil", r"sponsorlu değil", r"not sponsored", r"#notsponsored", r"not an ad\b",
    r"kimse (?:para )?(?:vermedi|ödemedi)", r"sıradan bir (?:müşteri|tüketici)")]


@register("claim.influencer-conduct")
def _influencer(text: str, ctx: CheckContext, params: dict) -> list[str]:
    if not ctx.sponsored:
        return []
    return [f"influencer:{m}" for m in _matches(_strings(text, ctx), _INFLUENCER)]


# --- claim.health-information-only -----------------------------------------------------------------------------
# Health-services regulation (RG 2025-11-12): information only; no fee, discount or campaign. Applies when the
# brand book's sector is health.

_HEALTH_AD = ["indirim*", "kampanya*", "ücretsiz", "bedava", "fırsat*", "kaçırmayın", "kaçırma", "fiyat*", "ücret",
              "ücreti", "taksit*", "hediye*", "bu ay", "bu hafta", "son gün", "en iyi", "lider", "garanti*",
              "discount*", "free", "offer*", "deal*", "limited time", "best clinic"]


@register("claim.health-information-only")
def _health(text: str, ctx: CheckContext, params: dict) -> list[str]:
    if (ctx.brand or {}).get("sector") != "health":
        return []
    return [f"health-ad:{p}" for p in found(_strings(text, ctx), _HEALTH_AD)]


# --- phrase.engagement-bait ------------------------------------------------------------------------------------

_BAIT = [re.compile(p) for p in (
    r"yorumlara \S+ yaz\w*", r"yorum(?:a|lara)? (?:yaz|bırak)\w*,? (?:dm|mesaj)", r"(?:dm|mesaj)\S* (?:atayım|göndereyim)",
    r"arkadaşını etiketle", r"arkadaşlarını etiketle", r"beğen ve paylaş", r"kaydet ve paylaş",
    r"\bcomment (?!on\b)[\w-]+", r"tag a friend", r"like and share", r"like & share", r"share if you")]


@register("phrase.engagement-bait")
def _bait(text: str, ctx: CheckContext, params: dict) -> list[str]:
    return [f"engagement-bait:{m}" for m in _matches(_strings(text, ctx), _BAIT)]
