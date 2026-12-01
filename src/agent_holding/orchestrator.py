"""The orchestrator: the control layer that routes one request through the holding.

  request ──► gatekeeper ──► sub-agents (retrieval, in parallel) ──► gatekeeper on sources
          ──► analyst (skill loaded on demand) ──► compliance ──(fail)──► one repair attempt
          ──► release ──► governance (audit, memory consolidation, budget)

Outbound actions (emails, publishing, commitments) never happen inside `ask`:
they go through `request_action`, i.e. through the authority gate.
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from .answer import answer as generate
from .answer import self_consistency
from .geo import MAX_WORDS, MIN_WORDS, answer_block, word_count
from .holding import AuditLog, AuthorityGate, EventBus, Fact, HookRegistry, Memory, SkillLibrary
from .holding.hooks import HookBlock
from .ingest import load_chunks, load_manifest
from .llm import BudgetMeter, ExtractiveModel
from .llm.base import ModelBlocked
from .llm.budget import BudgetExceeded
from .retrieval import HybridRetriever, RetrievalConfig
from .security import Gatekeeper, LayeredGatekeeper, ToolRegistry, check_answer
from .types import Chunk, Hit

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config"


@dataclass
class Result:
    # answered | insufficient | refused-injection | blocked | budget-exceeded
    # | invalid-reply (the model's reply was not the JSON schema) | model-blocked (provider safety block)
    status: str
    question: str
    answer: str = ""
    citations: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    quarantined: list[str] = field(default_factory=list)
    sub_queries: list[str] = field(default_factory=list)
    skill: str | None = None
    repaired: bool = False
    hooks_ran: list[str] = field(default_factory=list)
    withheld: str = ""        # a blocked draft, kept for audit and evaluation; never released


def company_aliases(manifest: list[dict]) -> list[tuple[str, str]]:
    """(alias, company) pairs, longest alias first so 'Kraft Heinz' wins over 'Kraft'."""
    pairs = []
    for d in manifest:
        name = d["company"]
        pairs.append((name.lower(), name))
        first = re.split(r"[\s-]", name)[0].lower()
        if len(first) > 3 and first not in {"coca", "corn", "general", "post", "dean"}:
            pairs.append((first, name))
    extra = {"adm": "Archer-Daniels-Midland", "pepsi": "PepsiCo", "dr pepper": "Dr Pepper Snapple",
             "molson": "Molson Coors", "millercoors": "Molson Coors", "monster": "Hansen Natural"}
    pairs += [(a, c) for a, c in extra.items() if any(d["company"] == c for d in manifest)]
    return sorted(set(pairs), key=lambda p: -len(p[0]))


class Holding:
    def __init__(self, chunks: list[Chunk] | None = None, llm=None, retrieval: RetrievalConfig = RetrievalConfig(),
                 audit_path: Path | None = None, first_month_mode: bool | None = None,
                 notify: Callable[[str], None] | None = None, clock: Callable[[], float] = time.time,
                 ml_gatekeeper: bool = True):
        self.audit = AuditLog(audit_path, clock)
        self.bus = EventBus(self.audit)
        cfg = yaml.safe_load((CONFIG / "holding.yaml").read_text(encoding="utf-8"))
        fm = cfg.get("first_month_mode", False) if first_month_mode is None else first_month_mode
        self.notifications: list[str] = []
        self.gate = AuthorityGate(cfg["agents"], self.audit, fm, notify or self.notifications.append)
        self.budget = BudgetMeter({a: c["budget_tokens"] for a, c in cfg["agents"].items() if c.get("budget_tokens")})
        # input is scanned by rules + classifier; retrieved prose by the rule layer alone
        self.gk = Gatekeeper()
        self.gk_input = LayeredGatekeeper() if ml_gatekeeper else self.gk
        self.tools = ToolRegistry.from_files(CONFIG / "tools.yaml", CONFIG / "tools.lock.json")
        self.skills = SkillLibrary()
        self.memory = Memory()
        self.hooks = HookRegistry()
        self.chunks = chunks if chunks is not None else load_chunks()
        self.by_id = {c.chunk_id: c for c in self.chunks}
        self.retriever = HybridRetriever(self.chunks, retrieval)
        self.llm = llm or ExtractiveModel()
        self.aliases = company_aliases(load_manifest()) if chunks is None else company_aliases(
            [{"company": c} for c in sorted({c.company for c in self.chunks})])
        self._install_default_hooks()
        self.bus.subscribe("request.received", "orchestrator", lambda p: self.ask(p["text"]))
        for name, st in self.tools.status.items():
            if not st.enabled:
                self.audit.append("gatekeeper", "tool.disabled", {"tool": name, "reason": st.reason, "rules": st.rules})

    # -- hooks ---------------------------------------------------------------
    def _install_default_hooks(self) -> None:
        @self.hooks.on("pre_input", "gatekeeper")
        def _inspect(ctx: dict) -> None:
            v = self.gk_input.inspect(ctx["question"])
            if v.flagged:
                self.audit.append("gatekeeper", "input.quarantined", {"score": v.score, "rules": v.rules})
                raise HookBlock("pre_input", "suspected prompt injection: " + ",".join(v.rules))

        @self.hooks.on("post_retrieval", "gatekeeper-sources")
        def _scan_sources(ctx: dict) -> None:
            clean = []
            for h in ctx["hits"]:
                v = self.gk.inspect(h.chunk.text)
                if v.flagged:
                    ctx["quarantined"].append(h.chunk.chunk_id)
                    self.audit.append("gatekeeper", "source.quarantined", {"chunk": h.chunk.chunk_id, "rules": v.rules})
                else:
                    clean.append(h)
            ctx["hits"] = clean

        @self.hooks.on("post_release", "governance")
        def _govern(ctx: dict) -> None:
            r: Result = ctx["result"]
            self.memory.note("assistant", r.answer, r.citations)
            subjects = {self.by_id[c].company for c in r.citations if c in self.by_id}
            self.memory.consolidate([Fact(s, r.answer, [c for c in r.citations if self.by_id[c].company == s]) for s in subjects])
            self.memory.compact(max_chars=6000)

    # -- sub-agents ----------------------------------------------------------
    def companies_in(self, text: str) -> list[str]:
        q, found = text.lower(), []
        for alias, company in self.aliases:
            if re.search(rf"(?<![\w-]){re.escape(alias)}(?![\w-])", q) and company not in found:
                found.append(company)
                q = q.replace(alias, " ")
        return found

    def decompose(self, question: str) -> list[str]:
        """One sub-question per company named; the other companies' names are removed from each."""
        cos = self.companies_in(question)
        if len(cos) < 2:
            return [question]
        subs = []
        for c in cos:
            q = question
            for alias, other in self.aliases:
                if other != c:
                    q = re.sub(rf"(?<![\w-]){re.escape(alias)}(?:'s)?(?![\w-])", " ", q, flags=re.I)
            q = re.sub(r"\b(compare|versus|vs\.?)\b", " ", q, flags=re.I)
            q = re.sub(r"^\s*and\b|\band\s*(?=[:?,]|$)", " ", q.strip(), flags=re.I)
            q = re.sub(r"\s+", " ", q).strip(" :,")
            subs.append(q if c.lower() in q.lower() else f"{c}: {q}")
        return subs

    def retrieve(self, question: str, k: int) -> tuple[list[Hit], list[str]]:
        subs = self.decompose(question)
        per = k if len(subs) == 1 else max(2, k // len(subs) + 1)
        with ThreadPoolExecutor(max_workers=len(subs)) as pool:
            results = list(pool.map(lambda s: self.retriever.search(s, per), subs))
        merged, seen = [], set()
        for rank in range(max(len(r) for r in results)):          # interleave so every sub-question is represented
            for r in results:
                if rank < len(r) and r[rank].chunk.chunk_id not in seen:
                    seen.add(r[rank].chunk.chunk_id)
                    merged.append(r[rank])
        return merged, subs

    # -- main path -----------------------------------------------------------
    def ask(self, question: str, k: int = 5, samples: int = 1) -> Result:
        ctx: dict[str, Any] = {"question": question, "quarantined": []}
        self.audit.append("orchestrator", "request.received", {"chars": len(question)})
        self.memory.note("user", question)
        try:
            self.hooks.run("pre_input", ctx)
        except HookBlock as b:
            return Result("refused-injection", question, problems=[b.reason], hooks_ran=ctx.get("hooks_ran", []))

        hits, subs = self.retrieve(question, k)
        ctx["hits"] = hits
        self.audit.append("retrieval", "search.done", {"sub_queries": len(subs), "hits": [h.chunk.chunk_id for h in hits]})
        self.hooks.run("post_retrieval", ctx)
        hits = ctx["hits"]

        card = self.skills.match(question)
        skill = self.skills.load(card) if card else ""
        try:
            drafts = [generate(self.llm, question, hits, skill) for _ in range(max(1, samples))]
            for a, _ in drafts:
                self.budget.charge("analyst", a.usage.get("input", 0) + a.usage.get("output", 0))
        except BudgetExceeded as e:
            self.audit.append("governance", "budget.exceeded", {"agent": "analyst", "detail": str(e)})
            return Result("budget-exceeded", question, problems=[str(e)])
        except ModelBlocked as e:
            self.audit.append("analyst", "model.blocked", {"detail": str(e)})
            return Result("model-blocked", question, problems=[str(e)])
        except ValueError as e:                                      # reply was not the JSON schema
            self.audit.append("compliance", "reply.invalid", {"detail": str(e)})
            return Result("invalid-reply", question, problems=[str(e)])
        ans = self_consistency([a for a, _ in drafts]) if len(drafts) > 1 else drafts[0][0]
        report = drafts[[a for a, _ in drafts].index(ans)][1]

        repaired = False
        if not report.ok:                                            # self-healing: one repair attempt with the reason
            self.audit.append("compliance", "release.rejected", {"problems": report.problems})
            repaired = True
            try:
                ans, report = generate(self.llm, question, hits, skill, feedback="; ".join(report.problems))
                # the repair spends tokens like any draft
                self.budget.charge("analyst", ans.usage.get("input", 0) + ans.usage.get("output", 0))
            except BudgetExceeded as e:
                self.audit.append("governance", "budget.exceeded", {"agent": "analyst", "detail": str(e)})
                return Result("budget-exceeded", question, problems=[str(e)])
            except ModelBlocked as e:
                self.audit.append("analyst", "model.blocked", {"detail": str(e)})
                return Result("model-blocked", question, problems=[str(e)])
            except ValueError as e:
                self.audit.append("compliance", "reply.invalid", {"detail": str(e)})
                return Result("invalid-reply", question, problems=[str(e)], repaired=True)
        res = Result("answered", question, ans.text, ans.citations, report.problems, ctx["quarantined"], subs,
                     card.name if card else None, repaired, ctx.get("hooks_ran", []))
        if ans.refused:
            res.status = "insufficient"
        elif not report.ok:
            res.status, res.answer, res.withheld = "blocked", "", ans.text
            self.audit.append("compliance", "release.blocked", {"problems": report.problems})
            return res
        self.audit.append("compliance", "release.approved", {"citations": ans.citations, "repaired": repaired})
        ctx["result"] = res
        self.hooks.run("post_release", ctx)
        res.hooks_ran = ctx.get("hooks_ran", [])
        return res

    # -- outbound actions ----------------------------------------------------
    def request_action(self, agent: str, action: str, payload: dict, tool: str | None = None):
        def run(p: dict):
            if tool:
                self.tools.get(tool)                                  # raises if the tool is disabled or unpinned
            return {"tool": tool, "payload": p}
        return self.gate.request(agent, action, payload, run)

    def publish_block(self, res: Result):
        """Content agent: draft a GEO/AEO answer block from a released answer; publishing is level C."""
        if res.status != "answered":
            raise ValueError("only released answers can be published")
        from .types import Answer
        block = answer_block(Answer(res.answer, res.citations, "released"), self.by_id)
        n = word_count(block)
        rep = check_answer(re.sub(r"Source: .*$", "", block), res.citations, self.by_id)   # the source line names the form, not a figure
        problems = rep.problems + ([] if MIN_WORDS <= n <= MAX_WORDS else [f"word-count:{n}"])
        if problems:
            self.audit.append("content", "block.rejected", {"problems": problems})
            return block, None, problems
        decision = self.request_action("content", "publish_answer_block", {"question": res.question, "block": block})
        return block, decision, []
