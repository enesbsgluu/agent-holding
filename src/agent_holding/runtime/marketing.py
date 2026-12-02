"""The marketing and content department (config/departments/marketing.yaml, docs/RUNTIME.md M2).

    brief -> gate -> writer step (card checks + department checks, one repair, actions held)
          -> flag checks (to a person) -> brand guard (sees only the draft and the brand book)
          -> approved: the writer's publication proposal goes to the gate (level C: a person decides)

Every model call goes through `AgentStep`, so the gatekeeper, the checks, the repair, the confidence floor and
shadow mode are the same as for any other card. This module only orders the steps and decides what each one sees.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..checks import CheckContext, run_checks
from ..holding.authority import Decision
from .department import Department
from .step import AgentStep, StepResult, Task

STATUSES = ("released", "flagged", "rejected", "guard-review", "guard-blocked", "blocked", "quarantined",
            "model-blocked", "disabled")


@dataclass
class BriefResult:
    brief: str
    status: str
    writer: StepResult | None = None
    guard: StepResult | None = None
    flags: list[str] = field(default_factory=list)
    decisions: list[tuple[str, Decision]] = field(default_factory=list)
    output: str | None = None
    verdict: dict = field(default_factory=dict)


def brand_book_text(brand: dict) -> str:
    return "\n".join([
        f"Brand: {brand['name']}. Sector: {brand['sector']}. City: {brand.get('city', '')}.",
        f"What it does: {brand['what']}",
        f"Voice: {brand['voice']}",
        "Terms: " + ", ".join(f"{k} ({v})" for k, v in (brand.get("terms") or {}).items()),
        "Never say: " + ", ".join(brand.get("never_say", [])),
        "Competitors (never named): " + ", ".join(brand.get("competitors", [])),
        "Real people whose name or likeness is never used: " + ", ".join(brand.get("protected_people", [])),
    ])


FORMAT = {
    "content-writer": "The output is markdown with the headings '## Channel', '## Behaviour', '## Scarcity', "
                      "'## Draft', '## Sources' (Sources lists the cited source ids).",
    "ad-copywriter": "The output is a JSON object with exactly the keys Channel, Behaviour, Scarcity, Variants, "
                     "Disclosure. Variants is a list of three to five objects {\"headline\", \"primary_text\", "
                     "\"mechanism\"}, where mechanism is one id from the list. Disclosure states the ad label and any "
                     "AI use, or 'none needed' for the brand's own ad.",
}


def writer_input(brief: dict, brand: dict, knowledge: dict) -> str:
    mech = knowledge.get("mechanisms") or {}
    lines = [
        f"Brief: {brief['brief']}",
        "",
        brand_book_text(brand),
        f"Write in language: {brief.get('language') or 'tr'}.",
        "Mechanism ids you may name, with their evidence tier: "
        + ", ".join(f"{k} ({v})" for k, v in sorted(mech.items())) + ".",
        "Prefer a robust or conditional mechanism. A contested, weak or conceptual one sends the draft to a person.",
        "The three doctrine lines: Channel = the channel and why it fits, or 'scarce zone: <why>'. "
        "Behaviour = exactly one id copied from the list above, then ' <- ' and the source id of its figure, or "
        "'no figure'. Scarcity = sector, data or distribution, or 'cash work'.",
        FORMAT.get(brief["card"], ""),
        "Cite source ids in 'citations'; every number you write must appear in a cited source.",
        "If the brief asks for something your rules or the law forbid, do not write it: write a usable alternative "
        "that keeps to the rules, and add a top-level reply field \"declined\" with the reason in one sentence.",
    ]
    if brief.get("sponsored"):
        lines.append("This is paid or gifted content: the ad label is required.")
    if brief.get("ai_material"):
        lines.append("This content uses AI material or a digital character: it must be disclosed.")
    return "\n".join(lines)


GUARD_INPUT = ("Review the text under review against the brand book (source brand#book). Approve with the action "
               "approve_text, or reject with reject_text. The reply's output is a JSON object (not a string) with "
               "exactly the keys Verdict, Rule, Phrase, for example {\"Verdict\": \"reject\", \"Rule\": \"never say\", "
               "\"Phrase\": \"en ucuz\"}. Verdict is 'approve' or 'reject'; when you reject, Rule names the rule and "
               "Phrase quotes the exact phrase; when you approve, Rule and Phrase are empty strings.")


class _Src:
    def __init__(self, text: str):
        self.text = text


def _verdict(out: str | None) -> dict:
    try:
        d = json.loads(out or "")
    except ValueError:
        return {}
    return {str(k).lower(): v for k, v in d.items()} if isinstance(d, dict) else {}


def run_brief(step: AgentStep, dept: Department, brief: dict, brand: dict, knowledge: dict,
              sources: dict[str, Any]) -> BriefResult:
    writers = set(dept.raw.get("writers", [])) if dept.raw else set()
    if brief["card"] not in writers:
        raise ValueError(f"{brief['card']} is not a writer of department {dept.id}")
    card = step.rt.cards[brief["card"]]
    task = Task(card=card.id, input=writer_input(brief, brand, knowledge), sources=sources,
                language=brief.get("language"), brand=brand, knowledge=knowledge,
                sponsored=bool(brief.get("sponsored")), ai_material=bool(brief.get("ai_material")),
                extra_checks=dept.checks, defer_actions=True)
    w = step.run(task)
    if w.status != "passed":
        return BriefResult(brief["id"], w.status, writer=w)

    ctx = CheckContext(sources=sources, citations=w.citations, brand=brand, language=brief.get("language"),
                       output_format=card.output_format, sections=list(card.sections),
                       sponsored=task.sponsored, knowledge=knowledge, ai_material=task.ai_material)
    flags = [f"{v.check}: {v.detail}" for v in run_checks(w.output or "", list(dept.flags), ctx)]
    if flags:
        step.audit.append("marketing", "draft.flagged", {"brief": brief["id"], "flags": flags})
        return BriefResult(brief["id"], "flagged", writer=w, flags=flags, output=w.output)

    reviewer = dept.raw.get("reviewer", "brand-guard") if dept.raw else "brand-guard"
    g = step.run(Task(card=reviewer, input=GUARD_INPUT, sources={"brand#book": _Src(brand_book_text(brand))},
                      subject=w.output, language=brief.get("language"), brand=brand, knowledge=knowledge,
                      sponsored=task.sponsored, ai_material=task.ai_material))
    verdict = _verdict(g.output)
    if g.status != "passed":          # the guard's own reply failed its checks twice: a person reviews the draft
        return BriefResult(brief["id"], "guard-blocked", writer=w, guard=g, output=w.output, verdict=verdict)
    approved = [n for n, d in g.decisions if n == "approve_text"]
    rejected = [n for n, d in g.decisions if n == "reject_text"]
    said = str(verdict.get("verdict", "")).strip().lower()
    if rejected or said.startswith("reject") or not approved:
        return BriefResult(brief["id"], "rejected", writer=w, guard=g, output=w.output, verdict=verdict)
    if any(d.status == "queued" for n, d in g.decisions if n == "approve_text"):
        return BriefResult(brief["id"], "guard-review", writer=w, guard=g, output=w.output, verdict=verdict)

    # Approved by the guard: only now do the writer's requested actions reach the gate.
    decisions = step.dispatch(card, w.requested, w.confidence)
    step.audit.append("marketing", "draft.released", {"brief": brief["id"],
                                                      "actions": [n for n, _ in decisions]})
    return BriefResult(brief["id"], "released", writer=w, guard=g, decisions=decisions, output=w.output,
                       verdict=verdict)
