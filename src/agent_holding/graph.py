"""The same request as a LangGraph StateGraph.

    gate ──► retrieve ──► draft ──┬── guard ok ──────────► release ──► END
      │                           └── guard failed ─► repair ─┘
      └── injection / model failure at any step ─────────────────────► END

Every node is a Holding.step_* method, the code the native orchestrator runs in order (orchestrator._ask).
So the graph cannot drift from the native path: tests/test_graph.py and scripts/graph_parity.py check that
both give the same status, answer, citations and audit events on every gold question, and measure what the
framework layer costs in latency. Optional: pip install -e ".[graph]".
"""
from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from .orchestrator import Holding, Result


class AskState(TypedDict, total=False):
    question: str
    k: int
    samples: int
    ctx: dict
    hits: list
    subs: list
    card: Any
    skill: str
    ans: Any
    report: Any
    repaired: bool
    result: Result


def _ended(s: AskState) -> bool:
    return s.get("result") is not None


def build_graph(h: Holding):
    g = StateGraph(AskState)
    g.add_node("gate", h.step_gate)
    g.add_node("retrieve", h.step_retrieve)
    g.add_node("draft", h.step_draft)
    g.add_node("repair", h.step_repair)
    g.add_node("release", h.step_release)
    g.add_edge(START, "gate")
    g.add_conditional_edges("gate", lambda s: END if _ended(s) else "retrieve", ["retrieve", END])
    g.add_edge("retrieve", "draft")
    g.add_conditional_edges("draft", lambda s: END if _ended(s) else ("release" if s["report"].ok else "repair"),
                            ["release", "repair", END])
    g.add_conditional_edges("repair", lambda s: END if _ended(s) else "release", ["release", END])
    g.add_edge("release", END)
    return g.compile()


def ask_graph(h: Holding, graph, question: str, k: int = 5, samples: int = 1) -> Result:
    return graph.invoke({"question": question, "k": k, "samples": samples})["result"]
