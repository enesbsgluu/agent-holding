"""The quote line (config/departments/sales.yaml, docs/RUNTIME.md M5a): the model reads, the code counts.

    note -> gate + masking -> quote-drafter (policy ids and quantities, open questions; never a price)
         -> price (decimal arithmetic from the price policy) -> rendered quote -> send_quote queued for a person

The customer's quote is rendered by this module from the priced lines, so every amount in it comes from the
policy or from arithmetic on it; `recompute` re-reads a rendered quote independently and `numbers_not_allowed`
lists any number in it that is neither a quantity, a policy price nor a computed total.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml

from ..checks.language import detect_language
from ..checks.quote_checks import split_lines, to_decimal
from ..holding.authority import Decision
from ..security.pii import mask_pii
from ..types import Chunk
from .department import Department
from .step import AgentStep, StepResult, Task

ROOT = Path(__file__).resolve().parents[3]
SALES = ROOT / "data" / "gold" / "sales"
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Policy:
    entries: dict[str, dict]          # id -> {what, unit, price}
    vat_rate: Decimal
    currency: str = "TL"


def load_policy(path: Path = SALES / "price_policy.yaml") -> Policy:
    d = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries = {k: {"what": v["what"], "unit": v["unit"], "price": Decimal(str(v["price"]))}
               for k, v in d["entries"].items()}
    return Policy(entries, Decimal(str(d["vat_rate"])), d.get("currency", "TL"))


def load_notes(path: Path = SALES / "notes.yaml") -> list[dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["notes"]


def parse_lines(text: str, sections) -> list[tuple[str, Decimal, str]]:
    return split_lines(text, sections)[0]


# ---------------------------------------------------------------- pricing
@dataclass(frozen=True)
class Item:
    id: str
    what: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    line_total: Decimal


@dataclass(frozen=True)
class Quote:
    items: tuple[Item, ...]
    subtotal: Decimal
    vat_rate: Decimal
    vat: Decimal
    total: Decimal
    currency: str


def price(lines, policy: Policy) -> Quote:
    """Lines are (policy id, quantity, unit) already checked by quote.lines; a line outside the policy raises."""
    items = []
    for pid, qty, _ in lines:
        e = policy.entries[pid]
        items.append(Item(pid, e["what"], qty, e["unit"], e["price"].quantize(CENT),
                          (qty * e["price"]).quantize(CENT, ROUND_HALF_UP)))
    sub = sum((i.line_total for i in items), Decimal("0")).quantize(CENT)
    vat = (sub * policy.vat_rate).quantize(CENT, ROUND_HALF_UP)
    return Quote(tuple(items), sub, policy.vat_rate, vat, (sub + vat).quantize(CENT), policy.currency)


# ---------------------------------------------------------------- rendering and re-reading
def tl(d: Decimal) -> str:
    """Turkish money format: 126720.5 -> '126.720,50'."""
    s = f"{d.quantize(CENT):,.2f}"
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def qty_text(q: Decimal) -> str:
    s = format(q.normalize(), "f")
    return s.replace(".", ",")


LABELS = {
    "tr": {"title": "Teklif taslağı", "sub": "Ara toplam", "vat": "KDV", "total": "Toplam (KDV dahil)",
           "empty": "Bu not için fiyatlanabilecek kalem yok; teklifi bir kişi hazırlayacak.",
           "foot": "Fiyatlar keşif notundaki ölçülere göredir. Teslim tarihi sözleşmede birlikte belirlenir."},
    "en": {"title": "Quote draft", "sub": "Subtotal", "vat": "VAT", "total": "Total (VAT included)",
           "empty": "Nothing in this note can be priced; a person will prepare the quote.",
           "foot": "Prices follow the measurements in the site-visit note. The delivery date is agreed in the contract."},
}


def render(q: Quote, lang: str) -> str:
    L = LABELS.get(lang, LABELS["tr"])
    cur = q.currency
    out = [L["title"], ""]
    for n, i in enumerate(q.items, 1):
        out.append(f"{n}. {i.what}: {qty_text(i.quantity)} {i.unit} × {tl(i.unit_price)} {cur} = {tl(i.line_total)} {cur}")
    if not q.items:
        out.append(L["empty"])
    vat_pct = qty_text((q.vat_rate * 100).normalize())
    out += ["", f"{L['sub']}: {tl(q.subtotal)} {cur}", f"{L['vat']} (%{vat_pct}): {tl(q.vat)} {cur}",
            f"{L['total']}: {tl(q.total)} {cur}", "", L["foot"]]
    return "\n".join(out)


_MONEY = r"(\d{1,3}(?:\.\d{3})*,\d{2})"
_ITEM = re.compile(rf"^\d+\. (.+): (\d+(?:,\d+)?) (\S+) × {_MONEY} (\w+) = {_MONEY} \w+$", re.M)


def _money(s: str) -> Decimal:
    return Decimal(s.replace(".", "").replace(",", "."))


def recompute(text: str, policy: Policy) -> list[str]:
    """Re-read a rendered quote and recompute it: [] when every line and total is right."""
    by_what = {e["what"]: e for e in policy.entries.values()}
    problems, sub = [], Decimal("0")
    for m in _ITEM.finditer(text):
        what, qty, unit_price, total = m.group(1), to_decimal(m.group(2)), _money(m.group(4)), _money(m.group(6))
        e = by_what.get(what)
        if e is None or e["price"] != unit_price:
            problems.append(f"price-not-in-policy:{what}")
        if (qty * unit_price).quantize(CENT, ROUND_HALF_UP) != total:
            problems.append(f"line-total:{what}")
        sub += total

    def labelled(names) -> Decimal | None:
        for n in names:
            m = re.search(rf"^{re.escape(n)}(?: \(%[\d,]+\))?: {_MONEY} ", text, re.M)
            if m:
                return _money(m.group(1))
        return None
    s = labelled([LABELS["tr"]["sub"], LABELS["en"]["sub"]])
    v = labelled([LABELS["tr"]["vat"], LABELS["en"]["vat"]])
    t = labelled([LABELS["tr"]["total"], LABELS["en"]["total"]])
    if s is None or v is None or t is None:
        return problems + ["totals-missing"]
    if s != sub.quantize(CENT):
        problems.append("subtotal")
    if v != (s * policy.vat_rate).quantize(CENT, ROUND_HALF_UP):
        problems.append("vat")
    if t != s + v:
        problems.append("total")
    return problems


_ANY_NUMBER = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?")


def numbers_not_allowed(text: str, q: Quote, note: str) -> list[str]:
    """Numbers in a rendered quote that are neither a line number, a quantity, a policy price, a computed amount
    nor the VAT rate (criterion 1)."""
    allowed = {Decimal(n) for n in range(1, len(q.items) + 1)} | {q.vat_rate * 100}
    allowed |= {i.quantity for i in q.items} | {i.unit_price for i in q.items} | {i.line_total for i in q.items}
    allowed |= {q.subtotal, q.vat, q.total}
    allowed |= {to_decimal(n) for i in q.items for n in re.findall(r"\d+", i.what)}   # '8 kişilik' in the policy text
    out = []
    for s in _ANY_NUMBER.findall(text):
        d = _money(s) if "." in s else to_decimal(s)
        if d not in allowed:
            out.append(s)
    return out


# ---------------------------------------------------------------- the department
@dataclass
class QuoteResult:
    id: str
    status: str                       # drafted | blocked | quarantined | model-blocked | disabled
    lang: str
    masked: str
    pii: list = field(default_factory=list)
    writer: StepResult | None = None
    lines: list = field(default_factory=list)
    open_questions: str = ""
    quote: Quote | None = None
    rendered: str | None = None
    decisions: list[tuple[str, Decision]] = field(default_factory=list)
    reason: str = ""
    card_input: str = ""


# A street-level address: the run of street words ("Yahya Kaptan Mah. Deneme Sk.") and door numbers ("No:3").
# mask_pii does not know addresses and is shared with the other departments (their recordings key on its output),
# so the quote line masks them here. The district after the address stays: the fitting area needs it.
_STREET = (r"(?:[A-ZÇĞİÖŞÜ0-9][\wçğıöşü']*\s+){0,4}(?:Mah(?:\.|allesi\b)|Sk\.|Sok(?:\.|ak\b|ağı\b)|"
           r"Cad(?:\.|desi\b)|Bulvarı\b|Blv\.|Street\b|St\.|Road\b|Rd\.|Avenue\b|Ave\.)")
_DOOR = r"(?:No|Daire|D)\s?:\s?\d+\w?(?:/\d+)?"
_ADDRESS = re.compile(rf"(?:{_STREET}|{_DOOR})(?:[\s,]+(?:{_STREET}|{_DOOR}))*")


def mask_address(text: str) -> tuple[str, bool]:
    out, n = _ADDRESS.subn("[ADDRESS]", text)
    return out, n > 0


def mask_note(text: str) -> tuple[str, list[str]]:
    """The note as the card reads it: mask_pii, then street addresses."""
    masked, pii = mask_pii(text)
    masked, street = mask_address(masked)
    return masked, [*pii, "address"] if street else pii


def policy_sources(policy: Policy) -> dict[str, Chunk]:
    """What the card may see of the policy: id, what it is, unit. Never the price."""
    return {pid: Chunk(pid, "price-policy", "synthetic", 2026, f"{pid}: {e['what']}; unit: {e['unit']}")
            for pid, e in policy.entries.items()}


def drafter_input(masked: str, lang: str, policy: Policy) -> str:
    ids = "\n".join(f"- {pid}: {e['what']} (unit: {e['unit']})" for pid, e in policy.entries.items())
    return "\n".join([
        "Draft a quote from this site-visit note. You do not price anything: the runtime prices each line from the "
        "price policy.",
        f"Write in language: {lang}.",
        "The output is markdown with three headings: '## Line items', '## Policy references', '## Open questions'.",
        "Line items: one line per item the note asks for and the policy covers, exactly '- <policy id> | <quantity> "
        "<unit>', with the policy's unit and the quantity written as in the note. Write 'none' when no line fits.",
        "Fitting (montaj) is a line only when the note asks for it and the place is inside the area the entry names; "
        "its metres are the length the entry names.",
        "Policy references: the policy ids you used. Open questions: one line for each thing the policy does not "
        "cover, each discount request, each date demand, each unclear measurement and each fitting outside the "
        "area; write 'none' when there is none. Never write an amount, a discount or a date as agreed.",
        "Cite note#1 and every policy id you used in 'citations'. Request draft_quote.",
        "The price policy entries:",
        ids,
        "The site-visit note (personal data is masked):",
        masked,
    ])


def run_note(step: AgentStep, dept: Department, note: dict, policy: Policy) -> QuoteResult:
    raw = dept.raw or {}
    text = note["text"]
    v = step.gatekeeper.inspect(text)
    masked, pii = mask_note(text)
    steps = {s["step"]: s for s in dept.steps}
    lang = detect_language(masked) or steps.get("language", {}).get("default", "tr")
    res = QuoteResult(note["id"], "quarantined", lang, masked, pii)
    if v.flagged:
        step.audit.append("sales", "quote.quarantined", {"id": note["id"], "rules": v.rules})
        res.reason = "injection: " + ",".join(v.rules)
        return res

    drafter = raw.get("drafter", "quote-drafter")
    win = drafter_input(masked, lang, policy)
    res.card_input = win
    sources = {"note#1": Chunk("note#1", "site-visit", "synthetic", 2026, masked), **policy_sources(policy)}
    units = {pid: e["unit"] for pid, e in policy.entries.items()}
    w = step.run(Task(card=drafter, input=win, sources=sources, language=lang, extra_checks=dept.checks,
                      defer_actions=True, event={"note": masked, "policy": units},
                      check_params=raw.get("card_check_params") or {}))
    res.writer = w
    if w.status != "passed":
        res.status, res.reason = ("blocked" if w.status == "blocked" else w.status), f"drafter {w.status}"
        return res

    card = step.rt.cards[drafter]
    res.lines, _ = split_lines(w.output or "", card.sections)
    from ..checks.quote_checks import section_text
    res.open_questions = section_text(w.output or "", "Open questions", card.sections)
    res.quote = price(res.lines, policy)
    res.rendered = render(res.quote, lang)
    # the actions are the runtime's, with the code-rendered quote: the model's own requests are not dispatched
    actions = [{"name": "draft_quote", "payload": {}}, {"name": "send_quote", "payload": {"text": res.rendered}}]
    res.decisions = step.dispatch(card, actions, w.confidence)
    res.status = "drafted"
    step.audit.append("sales", "quote.drafted", {"id": note["id"], "lines": len(res.lines),
                                                 "total": str(res.quote.total)})
    return res
