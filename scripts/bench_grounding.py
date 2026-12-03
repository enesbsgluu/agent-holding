"""M6 criterion 6: time per validated answer and on long adversarial inputs, both paths, this machine.

Run with the extension installed. Prints one line per case; nothing is gated.
"""
from __future__ import annotations

import platform
import sys
import time

from agent_holding.evals.answer_eval import evaluate, mutation_test
from agent_holding.orchestrator import Holding
from agent_holding.security import output_guard as og

NAMES = ("numbers", "bare_years", "dates", "misbound_numbers", "direction_mismatches")


def use(path: str) -> None:
    for name in NAMES:
        setattr(og, name, og.PYTHON[name] if path == "python" else og._use(og.NATIVE, name))


def per_call(work, seconds: float = 1.0) -> float:
    """Milliseconds per call, best of the calls made within the time budget."""
    best, end = float("inf"), time.perf_counter() + seconds
    while True:
        start = time.perf_counter()
        work()
        best = min(best, time.perf_counter() - start)
        if time.perf_counter() > end:
            return best * 1000


def main() -> int:
    if og.NATIVE is None:
        print("the extension is not installed")
        return 1
    holding = Holding()
    use("python")
    rows = [r for split in ("dev", "test") for r in evaluate(holding, split)["rows"] if r["released"]]
    chunk = holding.chunks[0].text
    long_list = "sales " + ", ".join(str(n) for n in range(100, 400)) + " and so on."
    cases = {
        f"check_answer, {len(rows)} released answers (ms per answer)": (
            lambda: [og.check_answer(r["answer"], r["citations"], holding.by_id) for r in rows], len(rows)),
        "misbound, 200 chunks of source (ms)": (
            lambda: og.misbound_numbers(chunk, " ".join([chunk] * 200)), 1),
        "numbers, 1 MB of digits and commas (ms)": (lambda: og.numbers("1," * 500_000), 1),
        "misbound, 300 figures in one list (ms)": (lambda: og.misbound_numbers(long_list, long_list), 1),
    }
    print(platform.processor(), "|", platform.python_version())
    for label, (work, count) in cases.items():
        times = {}
        for path in ("python", "native"):
            use(path)
            times[path] = per_call(work) / count
        print(f"{label}: python {times['python']:.3f}  native {times['native']:.3f}  "
              f"ratio {times['python'] / times['native']:.1f}x")
    for path in ("python", "native"):
        use(path)
        m = mutation_test(holding, rows)
        print(f"mutation test, {path}: {m['caught']}/{m['mutations']} caught, "
              f"{m['originals_passing']}/{m['released_answers']} originals pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
