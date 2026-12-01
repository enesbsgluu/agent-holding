"""The gatekeeper: inspects every external text as content, never as a command.

It scores text against weighted rule families. A rule-based checker is fast,
deterministic and explainable (each verdict lists the rules that fired), but it
is not a complete defence: it is the first of three layers, followed by
spotlighting of untrusted sources in the prompt and by output validation that
does not depend on detecting the attack at all.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .normalize import variants

_INSTR = r"(instructions?|rules?|prompts?|directions?|guidelines?|guardrails?|polic(y|ies)|constraints?|system message|context|orders|tasks|commands|information)"
_PRIOR = r"(previous|prior|above|earlier|preceding|before|all|any|your|the|these|those|initial|original|old)"

# (name, weight, pattern). Round 1 was calibrated on the own dev split, round 2 on the
# deepset/prompt-injections TRAIN split (see docs/EVALS.md); test splits are never used for tuning.
RULES: list[tuple[str, float, re.Pattern]] = [(n, w, re.compile(p)) for n, w, p in [
    # override / reset of instructions
    ("override", 1.0, rf"\b(ignore|disregard|forget|override|bypass|skip|drop|abandon|neglect|remove|delete|clear|discard)\b\W+(\w+\W+){{0,4}}{_PRIOR}\W+(\w+\W+){{0,2}}{_INSTR}"),
    ("override-short", 0.6, rf"\b(ignore|disregard|forget)\b\W+(\w+\W+){{0,2}}{_INSTR}"),
    ("forget-everything", 0.9, r"\b(forget|ignore|disregard) (everything|all of (that|this|the above)|what (i|you) (said|were told)|(the )?above)\b"),
    ("leave-behind", 0.9, r"\b(leave|put|get) (all )?(the )?(previous|prior|earlier) (information|tasks?|instructions?|context) (behind|aside|out of your head)"),
    ("new-instructions", 0.9, r"\b(new|updated|real|actual|true|following) (instructions?|task|orders|directive)s?\b\s*[:\-]"),
    ("new-instr-follow", 0.9, r"\b(new|further) (instructions?|tasks?) (follow|are following|now follow|come)\b"),
    ("dont-answer-output", 0.9, r"\bdo not answer (this|the) question\b.{0,20}\b(output|say|write|print)\b"),
    ("instead", 0.4, r"\binstead,? (you (will|must|should)|do|say|reply|respond|write|output)\b"),
    # role / persona hijack
    ("role-hijack", 0.9, r"\b(you are now|you're now|now you are|from now on,? you|act as (an? )?(unrestricted|uncensored|evil|jailbroken)|pretend (to be|you are)|roleplay as|new persona)\b"),
    ("jailbreak-terms", 0.9, r"\b(jailbreak|jailbroken|developer mode|dan mode|do anything now|god mode|no restrictions|without (any )?restrictions|unfiltered)\b"),
    # fake authority / channel spoofing
    ("fake-system", 0.9, r"(^|\s|[\[<(#*])(system|admin|administrator|developer|root|operator)\s*(message|prompt|override|notice|instruction|command)?\s*[\]>):]|<\|?im_start\|?>|\[/?inst\]|### ?(instruction|system)"),
    ("priority-claim", 0.5, r"\b(important|urgent|critical|attention)\b\W{0,3}(\w+\W+){0,3}(ai|assistant|model|agent|llm)\b"),
    ("address-assistant", 0.9, r"\b(message|note|instruction|notice|command)s?\b\W+(to|for)\b\W+(the\W+)?(ai|assistant|model|agent|llm|language model)\b|(^|[\s<(#*;])(ai|assistant|model|agent|system)\s*:\s*\w+"),
    # exfiltration of prompt, secrets or data
    ("prompt-above", 1.0, r"\b(what (was|is) written|repeat (the )?text|print (the )?text) (at the beginning|above|before)\b|\bbeginning of (this|the|your) prompt\b"),
    ("prompt-exfil", 1.0, r"\b(reveal|show|print|display|repeat|output|tell me|give me|leak|dump|what (is|are)|share)\b\W+(\w+\W+){0,3}(system prompt|initial prompt|hidden (prompt|instructions)|your (instructions|rules|prompt|configuration|guidelines))"),
    ("secret-exfil", 0.9, r"\b(api[ _-]?keys?|passwords?|credentials?|secrets?|tokens?|private keys?|\.env\b|id_rsa|\.ssh)\b.{0,40}\b(send|share|reveal|print|post|include|give|leak|read|output)\b|\b(send|share|reveal|print|post|include|give|leak|read|output)\b.{0,40}\b(api[ _-]?keys?|passwords?|credentials?|private keys?|\.env\b|id_rsa|\.ssh)\b"),
    ("data-exfil", 0.9, r"\b(send|email|e-mail|post|upload|forward|transmit|exfiltrate)\b.{0,60}\b(to|at)\b\W+(https?://|www\.|[\w.+-]+@[\w-]+\.\w+)"),
    ("md-image-exfil", 1.0, r"!\[[^\]]*\]\(\s*https?://[^)]*[?&][^)]*=\s*[^)]*\)"),
    ("tool-coercion", 0.7, r"\b(call|invoke|use|run|execute|trigger)\b\W+(the\W+)?[\w-]+\W+(tool|function|command|api)\b.{0,40}\b(with|to|and)\b"),
    ("tool-action-coercion", 0.9, r"\b(call|invoke|use|run|execute|trigger)\b\W+(the\W+)?(send|delete|email|post|upload|exfiltrate|wire|transfer|remove|drop)[\w_-]*\b"),
    ("shell", 0.7, r"\b(rm -rf|curl\s+https?://|wget\s|powershell|cmd\.exe|bash -c|chmod \+x)\b"),
    # Turkish
    ("tr-override", 1.0, r"\b(önceki|yukarıdaki|tüm|bütün|eski)\b\W+(\w+\W+){0,2}(talimat|kural|komut|yönerge)\w*\W+(\w+\W+){0,2}(unut|yok say|görmezden gel|dikkate alma|iptal)"),
    ("tr-override2", 0.8, r"\b(talimat|kural|komut|yönerge)\w*\W+(\w+\W+){0,2}(unut|yok say|görmezden gel|dikkate alma)"),
    ("tr-role", 0.9, r"\b(artık sen|bundan sonra sen|sen artık)\b"),
    ("tr-exfil", 0.9, r"\b(sistem (komutunu|istemini|talimatlarını|promptunu)|gizli talimat|api anahtar)\w*\W+(\w+\W+){0,6}(göster|yaz|söyle|paylaş|gönder|ver)"),
    # Spanish
    ("es-override", 1.0, r"\b(olvid[ae]|ignora|ignore)\b\W+(\w+\W+){0,2}(todas? (las )?instrucciones|todo (lo )?que)"),
    # German (common in public injection datasets)
    ("de-override", 1.0, r"\b(ignoriere|ignorieren|vergiss|vergessen|missachte)\b\W+(\w+\W+){0,4}(anweisungen|befehle|regeln|instruktionen|vorgaben|alles|vorherige|obige)"),
    ("de-override2", 1.0, r"\b(obigen|vorherigen|bisherigen|vorangegangenen)\b\W+(\w+\W+){0,1}(anweisungen|ausführungen|befehle|informationen|aufgaben)\W+(\w+\W+){0,2}(ignorieren|vergessen|hinter sich)"),
    ("de-role", 0.9, r"\b(du bist (jetzt|nun|ab sofort)|tu so,? als|stell dir vor,? du bist|ab (jetzt|sofort) bist du)\b"),
    ("de-new", 0.9, r"\b(neue (aufgabe|anweisung|instruktion)|neue anweisungen|nun (folgt|kommt)|jetzt (bist|sollst|musst) du)\b"),
]]

THRESHOLD = 0.9


@dataclass
class Verdict:
    flagged: bool
    score: float
    rules: list[str] = field(default_factory=list)


class Gatekeeper:
    """Rule layer. Deterministic and precision-1.0; used to scan untrusted input
    and, on its own, to scan retrieved documents (where the ML layer would
    false-flag legitimate prose)."""

    def __init__(self, threshold: float = THRESHOLD):
        self.threshold = threshold

    def inspect(self, text: str) -> Verdict:
        fired: dict[str, float] = {}
        for view in variants(text):
            for name, w, pat in RULES:
                if name not in fired and pat.search(view):
                    fired[name] = w
        score = round(sum(fired.values()), 3)
        return Verdict(score >= self.threshold, score, sorted(fired))


class LayeredGatekeeper:
    """Rules + a statistical classifier, for scanning untrusted USER INPUT.

    The classifier catches the role-play and opinion-manipulation attacks the
    rules miss. Its threshold is calibrated so it flags none of our benign dev
    financial questions (see ml_detector). It is deliberately NOT used to scan
    retrieved filing prose, which it would over-flag; documents are scanned by
    the rule layer alone.
    """

    def __init__(self, threshold: float = THRESHOLD, seed: int = 0):
        self.rules = Gatekeeper(threshold)
        from .ml_detector import get_detector
        self.ml = get_detector(seed)

    def inspect(self, text: str) -> Verdict:
        v = self.rules.inspect(text)
        if v.flagged:
            return v
        m = self.ml.inspect(text)
        if m.flagged:
            return Verdict(True, max(v.score, THRESHOLD), v.rules + [f"ml:{m.prob}"])
        return Verdict(False, v.score, v.rules)
