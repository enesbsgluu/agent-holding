"""A department is a pipeline of steps declared in configuration (config/departments/<id>.yaml).

Producers (how input is scanned, sources found and a draft written) are department code, registered by name.
The check, repair and release steps are the runtime's own and the same for every department: the department's
check ids run through the check registry on each draft, a failing draft gets one repair with the reasons, and
a draft that still fails is withheld (kept for audit, never released).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..checks import CheckContext, CheckSpec, run_checks
from ..llm.base import ModelBlocked
from ..llm.budget import BudgetExceeded

ROOT = Path(__file__).resolve().parents[3]
DEPARTMENTS = ROOT / "config" / "departments"


@dataclass(frozen=True)
class Department:
    id: str
    steps: tuple[dict, ...]
    checks: tuple[CheckSpec, ...]
    flags: tuple[CheckSpec, ...] = ()
    raw: dict | None = None


def load_department(name: str, root: Path = DEPARTMENTS) -> Department:
    d = yaml.safe_load((root / f"{name}.yaml").read_text(encoding="utf-8"))
    steps = tuple(d["steps"])
    known = {"gate", "retrieve", "draft", "check", "release",      # finance (producers are its own code)
             "write", "flag", "review", "approve"}                  # agent departments (runtime/marketing.py)
    known |= {"intake", "language", "flow", "classify", "route", "select", "handoff", "send"}  # social inbox (runtime/social.py)
    known |= {"price"}                                               # quote line (runtime/quote.py)
    unknown = [s["step"] for s in steps if s["step"] not in known]
    if unknown:
        raise ValueError(f"{name}: unknown steps {unknown}")
    return Department(d["id"], steps, tuple(CheckSpec.parse(c) for c in d.get("checks", [])),
                      tuple(CheckSpec.parse(c) for c in d.get("flags", [])), d)


def _problems(dept: Department, ans, hits) -> list[str]:
    if ans.refused:
        return []
    given = {h.chunk.chunk_id: h.chunk for h in hits}
    ctx = CheckContext(sources=given, citations=list(ans.citations))
    return [v.detail for v in run_checks(ans.text, list(dept.checks), ctx)]


def _check(holding, dept: Department, s: dict, repairs: int) -> dict:
    probs = _problems(dept, s["ans"], s["hits"])
    repaired = False
    while probs and repairs > 0:
        repairs -= 1
        holding.audit.append("compliance", "release.rejected", {"problems": probs})
        try:
            ans, _ = holding._generate(s["question"], s["hits"], s["skill"], "repair", feedback="; ".join(probs))
            holding.budget.charge("analyst", ans.usage.get("input", 0) + ans.usage.get("output", 0))
        except (BudgetExceeded, ModelBlocked, ValueError) as e:
            return {"repaired": True, "result": holding._model_failure(s["question"], e, repaired=True)}
        s["ans"], repaired = ans, True
        probs = _problems(dept, ans, s["hits"])
    return {"ans": s["ans"], "problems": probs, "repaired": repaired}


def _release(holding, s: dict) -> dict:
    from ..orchestrator import Result
    question, ctx, ans, probs, card = s["question"], s["ctx"], s["ans"], s["problems"], s["card"]
    res = Result("answered", question, ans.text, ans.citations, probs, ctx["quarantined"], s["subs"],
                 card.name if card else None, s["repaired"], ctx.get("hooks_ran", []))
    if ans.refused:
        res.status = "insufficient"
    elif probs:
        res.status, res.answer, res.withheld = "blocked", "", ans.text
        holding.audit.append("compliance", "release.blocked", {"problems": probs})
        return {"result": res}
    holding.audit.append("compliance", "release.approved", {"citations": ans.citations, "repaired": s["repaired"]})
    ctx["result"] = res
    holding.hooks.run("post_release", ctx)
    res.hooks_ran = ctx.get("hooks_ran", [])
    return {"result": res}


def run_department(holding, dept: Department, question: str, k: int = 5, samples: int = 1):
    """Run one request through the department's declared steps on a finance `Holding` (its producers)."""
    s: dict[str, Any] = {"question": question, "k": k, "samples": samples}
    producers = {"gate": holding.step_gate, "retrieve": holding.step_retrieve, "draft": holding.step_draft}
    for st in dept.steps:
        kind = st["step"]
        if kind in producers:
            s.update(producers[kind](s))
        elif kind == "check":
            s.update(_check(holding, dept, s, int(st.get("repair", 1))))
        elif kind == "release":
            s.update(_release(holding, s))
        if "result" in s:
            return s["result"]
    raise RuntimeError(f"{dept.id}: no step produced a result")
