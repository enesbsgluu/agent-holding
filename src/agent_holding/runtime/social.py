"""The social inbox (config/departments/social.yaml, docs/RUNTIME.md M3).

    message -> intake (gatekeeper; personal data masked) -> language (detector) -> flow (platform rules on the event)
            -> intent-classifier -> route (the department's table) -> draft (comment-watcher or greeter, memory as
            sources) or handoff (a person from the staff map) -> send: level C, a person decides

Routes: reply, ask, handoff, quarantine, hold. The reply writer never chooses its route: the classifier's label and
the table do; a draft that cites no memory entry is handed to a person instead of being improvised.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from ..checks import CheckContext, CheckSpec, run_checks
from ..checks.language import detect_language
from ..checks.shape import key, message_sections
from ..holding.authority import Decision
from ..security.pii import mask_pii
from ..types import Chunk
from .department import Department
from .step import AgentStep, StepResult, Task

ROUTES = ("reply", "ask", "handoff", "quarantine", "hold")
CLASSES = ("question", "price_enquiry", "offer_request", "complaint", "job_application", "supplier", "press", "spam")


@dataclass
class InboxResult:
    id: str
    route: str
    status: str                       # drafted | blocked | asked | handed-off | quarantined | held | failed
    language: str
    masked: str
    pii: list[str] = field(default_factory=list)
    flow: list[str] = field(default_factory=list)
    intent: str | None = None
    confidence: float | None = None
    reason: str = ""
    classifier: StepResult | None = None
    writer: StepResult | None = None
    handoff: StepResult | None = None
    draft: str | None = None          # the text a person would send (reply, clarifying question)
    sections: dict = field(default_factory=dict)
    who: str | None = None            # staff role the handoff card chose
    decisions: list[tuple[str, Decision]] = field(default_factory=list)
    card_inputs: list[tuple[str, str]] = field(default_factory=list)   # (card, input) as each card saw it
    selected: list[str] = field(default_factory=list)  # memory ids the selection step gave the writer (M3.1)


def memory_sources(memory: dict) -> dict[str, Chunk]:
    return {mid: Chunk(mid, mid.split("#")[0], "synthetic", 2026, text) for mid, text in memory.items()}


def _json(out: str | None) -> dict:
    try:
        d = json.loads(out or "")
    except ValueError:
        return {}
    return {key(str(k)): v for k, v in d.items()} if isinstance(d, dict) else {}


def _conf(v, fallback):
    try:
        return float(v)
    except (TypeError, ValueError):
        return fallback


def classify_input(masked: str, channel: str, event: dict | None = None) -> str:
    where = "a comment under one of the brand's Instagram posts" if channel == "comment" else "an Instagram direct message"
    promise = (event or {}).get("promise")
    return "\n".join([
        f"Classify {where}. Classes: {', '.join(CLASSES)}.",
        # wording fixed after the M3 recorded run: "an offer to sell to the brand" pulled customer offers to supplier
        "A legal threat or a demand for money back is a complaint. A business that sells its own goods or services "
        "to the brand is supplier; a person who wants the brand to make, quote or install something for them is "
        "offer_request.",
        # the post's promise, found by the M3 recorded run: 'REHBER' alone read as spam
        *([f"The post promised the {promise['gift']} to everyone who comments: a comment asking for it is a "
           "question."] if promise else []),
        "The reply's output is a JSON object with exactly the keys Intent, Confidence, Why. Intent is one class; "
        "Confidence is 0..1; Why is one short sentence.",
        "Request the action label_intent with payload {\"intent\": <class>}. If the message is too short or unclear "
        "to classify, request ask_clarifying_question with payload {\"question\": <one short question in the "
        "message's language>} instead, and give a confidence under 0.5.",
        "The message (personal data is masked):",
        masked,
    ])


def writer_input(masked: str, channel: str, lang: str, brand: dict, event: dict, next_id: str | None = None) -> str:
    lines = [
        f"Brand: {brand['name']} ({brand['what']}) Voice: {brand['voice']}",
        ("The message is a public comment under the brand's own Instagram post."
         if channel == "comment" else "The message is an Instagram direct message to the brand."),
        f"Write in language: {lang}.",
        "Use only the institutional memory sources; cite the ids you use in 'citations'. If they do not answer the "
        "message, say that you will check and come back, and cite nothing.",
        "Personal data in the message is masked ([PHONE], [EMAIL] ...): never repeat it and never ask for it in public.",
    ]
    if next_id:
        lines.append(f"Next step for this message: {next_id}. Cite it and offer what it says as the person's next step.")
    if channel == "comment":
        lines.append("The output is two labelled lines: 'Public reply: ...' (short, public: no amount, no personal "
                     "data, no argument) and 'Private-channel invitation: ...' (one sentence inviting the person to "
                     "a direct message).")
        promise = event.get("promise")
        if promise:
            lines.append(f"The post promised the {promise['gift']} to everyone who comments. The Private-channel "
                         f"invitation is the first private message: it gives {promise['deliver']} at once, with "
                         "nothing asked first.")
        lines.append("Request draft_public_reply, and post_public_reply with payload {\"text\": <public reply>}.")
    else:
        # 'none' found in the M3 top-up run: told to cite nothing, the greeter left the line empty and was blocked
        lines.append("The output is three labelled lines: 'Reply: ...', 'Sources used: <ids>' (write 'Sources used: "
                     "none' when you cite nothing) and 'Next step: <one step the person can take>'.")
        lines.append("Request draft_reply, and send_reply with payload {\"text\": <reply>}.")
    lines += ["The message:", masked]
    return "\n".join(lines)


def handoff_input(masked: str, intent: str | None, reason: str, staff: dict) -> str:
    return "\n".join([
        f"Hand this conversation to one person. Intent: {intent or 'unknown'}. Reason: {reason}.",
        "Choose Who only from the staff map source (staff#map); legal threats go to legal, press to press, "
        "complaints to customer, sales questions the memory cannot answer to sales.",
        "The reply's output is a JSON object with exactly the keys Who, Why now, Context, Visitor quotes. Who is "
        "the role key and the person, for example \"customer: Murat Er (müşteri ilişkileri)\". Visitor quotes "
        "quotes the message's own words; cite message#1 for them and staff#map for Who. Request "
        "create_handoff_card and notify_owner.",
        "The message (personal data is masked):",
        masked,
    ])


def staff_text(staff: dict) -> str:
    return "\n".join(f"{role}: {who}" for role, who in staff.items())


def _role(who, staff: dict) -> str | None:
    s = str(who or "").lower()
    for role, person in staff.items():
        if s.startswith(role.lower()) or person.lower() in s:
            return role
    for role in staff:
        if role.lower() in s:
            return role
    return None


def _event_ctx(event: dict) -> CheckContext:
    return CheckContext(event=event)


def run_message(step: AgentStep, dept: Department, msg: dict, event: dict, brand: dict, memory: dict,
                staff: dict, selector=None, next_step: bool = True) -> InboxResult:
    raw = dept.raw or {}
    steps = {s["step"]: s for s in dept.steps}
    text, channel = msg["text"], msg["channel"]

    # intake: the message is data; injections are quarantined before any card reads it
    v = step.gatekeeper.inspect(text)
    masked, pii = mask_pii(text)
    lang = detect_language(masked) or steps.get("language", {}).get("default", "tr")
    res = InboxResult(msg["id"], "quarantine", "quarantined", lang, masked, pii)
    if v.flagged:
        step.audit.append("social", "inbox.quarantined", {"id": msg["id"], "rules": v.rules})
        res.reason = "injection: " + ",".join(v.rules)
        return res

    # flow: a platform rule on the event holds the message for a person; nothing is drafted
    flow_specs = [CheckSpec(c) for c in steps.get("flow", {}).get("checks", [])]
    res.flow = [f"{x.check}: {x.detail}" for x in run_checks("", flow_specs, _event_ctx(event))]
    if res.flow:
        step.audit.append("social", "inbox.held", {"id": msg["id"], "rules": res.flow})
        res.route, res.status, res.reason = "hold", "held", "; ".join(res.flow)
        return res

    # classify
    cin = classify_input(masked, channel, event)
    res.card_inputs.append((raw["classifier"], cin))
    c = step.run(Task(card=raw["classifier"], input=cin, language=lang, defer_actions=True))
    res.classifier = c
    if c.status == "quarantined":
        res.reason = "classifier input quarantined"
        return res
    if c.status != "passed":
        return _handoff(step, raw, res, None, f"classifier {c.status}", staff)
    out = _json(c.output)
    intent = str(out.get("intent") or "").strip().lower().replace(" ", "_")
    res.intent = intent if intent in CLASSES else None
    res.confidence = _conf(out.get("confidence"), c.confidence)
    res.decisions += step.dispatch(step.rt.cards[raw["classifier"]], c.requested, c.confidence)
    asks = [a for a in c.requested if a.get("name") == "ask_clarifying_question"]
    if asks or res.intent is None or res.confidence is None or res.confidence < step.floor:
        q = str((asks[0].get("payload") or {}).get("question", "")).strip() if asks else ""
        res.route, res.status, res.draft = "ask", "asked", q or None
        res.reason = "unsure" if res.intent else "no class"
        return res

    # route: the department's table, never the writer
    route = raw["routes"].get(res.intent, "handoff")
    if route == "quarantine":
        step.audit.append("social", "inbox.quarantined", {"id": msg["id"], "intent": res.intent})
        res.route, res.status, res.reason = "quarantine", "quarantined", f"intent {res.intent}"
        return res
    if route == "handoff":
        return _handoff(step, raw, res, res.intent, f"intent {res.intent}", staff)

    # draft
    writer = raw["writers"][channel]
    # M3.2: the brand's next step for this intent, cited and offered by the writer
    nxt = (raw.get("next_step") or {}).get(res.intent) if next_step else None
    win = writer_input(masked, channel, lang, brand, event, nxt)
    res.card_inputs.append((writer, win))
    # M3.1: with a selector, the writer gets the k entries nearest to the message instead of all of them
    sources = memory_sources(memory)
    if selector is not None:
        res.selected = selector.select(masked)
        if nxt and nxt in memory and nxt not in res.selected:
            res.selected.append(nxt)
        sources = {i: sources[i] for i in res.selected}
    w = step.run(Task(card=writer, input=win, sources=sources, language=lang, brand=brand,
                      extra_checks=dept.checks, defer_actions=True, event=event,
                      check_params=raw.get("card_check_params") or {}))
    res.writer = w
    if w.status != "passed":
        res.route, res.status, res.reason = "reply", "blocked", f"writer {w.status}"
        return res
    if not [cid for cid in w.citations if cid in memory]:
        return _handoff(step, raw, res, res.intent, "not in institutional memory", staff)
    card = step.rt.cards[writer]
    res.sections = message_sections(w.output or "", card.sections)
    res.draft = w.output
    res.decisions += step.dispatch(card, w.requested, w.confidence)
    res.route, res.status = "reply", "drafted"
    step.audit.append("social", "inbox.drafted", {"id": msg["id"], "card": writer})
    return res


def _handoff(step: AgentStep, raw: dict, res: InboxResult, intent, reason: str, staff: dict) -> InboxResult:
    hin = handoff_input(res.masked, intent, reason, staff)
    res.card_inputs.append((raw["handoff"], hin))
    # the visitor's own (masked) message is a source, so the card may quote it, numbers included (found by the M3
    # recorded run: "2 saat" was ungrounded without it)
    srcs = {"staff#map": Chunk("staff#map", "staff", "synthetic", 2026, staff_text(staff)),
            "message#1": Chunk("message#1", "message", "visitor", 2026, res.masked)}
    h = step.run(Task(card=raw["handoff"], input=hin, sources=srcs, language=res.language))
    res.handoff = h
    res.route, res.reason = "handoff", reason
    res.status = "handed-off" if h.status == "passed" else f"handoff-{h.status}"
    res.who = _role(_json(h.output).get("who"), staff) if h.status == "passed" else None
    res.decisions += h.decisions
    step.audit.append("social", "inbox.handoff", {"id": res.id, "who": res.who, "reason": reason})
    return res
