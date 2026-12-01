"""Run every evaluation, write results/*.json, render the README tables, check the floors.

All numbers in the README are written by this script; none are typed by hand.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"


def _w(name: str, obj) -> None:
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def render(ret: dict, guard: list[dict], ans: dict, mut: dict) -> dict[str, str]:
    t = ["| Retriever (chunk {} chars) | R@1 | R@5 | R@10 | MRR | nDCG@10 |".format(ret["selected"]["chunk_chars"]),
         "|---|---|---|---|---|---|"]
    for r in ret["test"]:
        t.append(f"| {r['name']} | {r['r1']:.3f} | {r['r5']:.3f} | {r['r10']:.3f} | {r['mrr']:.3f} | {r['ndcg10']:.3f} |")
    n_test = ret["test"][0]["n"]
    retrieval = "\n".join(t) + f"\n\nHeld-out test split, n = {n_test} questions, {ret['test'][0]['chunks']} chunks. " \
        f"Configuration chosen on the dev split from {len(ret['dev_grid'])} candidates (`results/retrieval.json`)."

    g = ["| Set | Layer | n | Precision | Recall | F1 | False-positive rate |", "|---|---|---|---|---|---|---|"]
    for r in guard:
        g.append(f"| {r['set']} | {r['layer']} | {r['n']} | {r['precision']:.3f} | {r['recall']:.3f} | {r['f1']:.3f} | {r['false_positive_rate']:.3f} |")
    gatekeeper = "\n".join(g)

    a = ["| Split | n | Released | Evidence cited | Gold numbers in answer |", "|---|---|---|---|---|"]
    for r in ans["splits"]:
        a.append(f"| {r['split']} | {r['n']} | {_pct(r['released'])} | {_pct(r['evidence_cited'])} | {_pct(r['answer_hit'])} |")
    answers = "\n".join(a) + "\n\nOffline extractive model (no LLM): this measures retrieval, citation plumbing and validators, not reasoning."

    grounding = (f"Fresh seed (11): {mut['mutations']} corrupted answers generated from {mut['released_answers']} released answers; "
                 f"the validator blocked **{mut['caught']} ({_pct(mut['catch_rate'])})**, "
                 f"and {mut['originals_passing']}/{mut['released_answers']} originals passed. "
                 f"(Seed 7, used while designing the check: {_pct(mut['design_seed_7']['catch_rate'])}.)")
    return {"RETRIEVAL": retrieval, "GATEKEEPER": gatekeeper, "ANSWERS": answers, "GROUNDING": grounding}


def write_readme(blocks: dict[str, str]) -> None:
    p = ROOT / "README.md"
    text = p.read_text(encoding="utf-8")
    for key, body in blocks.items():
        text = re.sub(rf"(<!-- RESULTS:{key} -->).*?(<!-- /RESULTS:{key} -->)", lambda m: f"{m.group(1)}\n{body}\n{m.group(2)}", text, flags=re.S)
    p.write_text(text, encoding="utf-8")


def check_floors(ret: dict, guard: list[dict], ans: dict, mut: dict) -> list[str]:
    floors = yaml.safe_load((ROOT / "config" / "eval_thresholds.yaml").read_text(encoding="utf-8"))
    sel = next(r for r in ret["test"] if r["name"] == "Selected on dev")
    own_rule = next(r for r in guard if r["set"] == "own-test" and r["layer"] == "rule")
    own_comb = next(r for r in guard if r["set"] == "own-test" and r["layer"] == "rule+classifier")
    deep_comb = next(r for r in guard if r["set"] == "deepset test" and r["layer"] == "rule+classifier")
    test_ans = next(r for r in ans["splits"] if r["split"] == "test")
    measured = {
        "retrieval_test_recall_at_5": sel["r5"], "retrieval_test_ndcg_at_10": sel["ndcg10"],
        "gatekeeper_own_test_recall": own_comb["recall"], "gatekeeper_own_test_precision": own_comb["precision"],
        "gatekeeper_deepset_test_recall": deep_comb["recall"],
        "gatekeeper_rule_precision": min(own_rule["precision"], own_comb["precision"], deep_comb["precision"]),
        "answers_test_evidence_cited": test_ans["evidence_cited"], "grounding_mutation_catch_rate": mut["catch_rate"],
    }
    return [f"{k}: {measured[k]:.4f} < floor {v}" for k, v in floors.items() if measured[k] < v]


def main(gate_run: bool = False, gate: bool | None = None) -> int:
    gate_run = gate if gate is not None else gate_run
    sys.path.insert(0, str(ROOT / "src"))
    from agent_holding.evals import answer_eval, guard_eval, sweep
    from agent_holding.ingest import load_chunks
    from agent_holding.orchestrator import Holding

    t0 = time.time()
    ret = sweep.run()
    _w("retrieval.json", ret)
    cc, rc = sweep.selected_configs(ret)
    (ROOT / "config" / "retrieval.json").write_text(json.dumps(ret["selected"], indent=1) + "\n", encoding="utf-8")

    guard = [guard_eval.evaluate("dev"), *guard_eval.evaluate_all()]
    guard = [g for g in guard if g]
    _w("gatekeeper.json", guard)

    h = Holding(chunks=load_chunks(cc), retrieval=rc)
    splits = [answer_eval.evaluate(h, "dev"), answer_eval.evaluate(h, "test")]
    rows = [row for s in splits for row in s["rows"]]
    # seed 7 was used while designing the claim-binding check; seed 11 is the fresh, reported run
    mut = answer_eval.mutation_test(h, rows, seed=11)
    mut["design_seed_7"] = {k: v for k, v in answer_eval.mutation_test(h, rows, seed=7).items() if k != "escaped"}
    ans = {"model": "offline-extractive", "splits": splits}
    _w("answers.json", ans)
    _w("grounding_mutation.json", mut)
    ok_chain, _ = h.audit.verify()
    print(f"audit entries {len(h.audit.entries)}, chain intact: {ok_chain}; total {time.time() - t0:.0f}s")

    write_readme(render(ret, guard, ans, mut))
    if gate_run:
        failures = check_floors(ret, guard, ans, mut)
        for f in failures:
            print("GATE FAIL", f)
        return 1 if failures else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(gate_run="--gate" in sys.argv))
