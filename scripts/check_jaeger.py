"""CI check: the request's spans reached Jaeger through OTLP.

    python scripts/check_jaeger.py http://localhost:16686 agent-holding

Reads the operation names Jaeger recorded for the service, through the v3 API with the older UI API as a
fallback, and waits up to 60 s for the batch exporter to deliver. Exits 1 and prints what it got otherwise.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

WANT = {"holding.ask", "retrieval", "retrieval.subagent", "analyst.generate"}


def get(url: str):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except urllib.error.URLError as e:
        return 0, str(e)


def operations(base: str, service: str) -> tuple[set[str], list[str]]:
    seen, raw = set(), []
    for path, key in ((f"/api/v3/operations?service={service}", "operations"), (f"/api/operations?service={service}", "data")):
        code, body = get(base + path)
        raw.append(f"{path} -> {code} {body[:200]}")
        if code == 200:
            try:
                items = json.loads(body).get(key) or []
                seen |= {i["name"] if isinstance(i, dict) else i for i in items}
            except (json.JSONDecodeError, AttributeError, KeyError, TypeError):
                pass
    return seen, raw


def main() -> int:
    base, service = sys.argv[1].rstrip("/"), sys.argv[2]
    t0 = time.time()
    while True:
        seen, raw = operations(base, service)
        if WANT <= seen:
            print("Jaeger recorded:", sorted(seen))
            return 0
        if time.time() - t0 > 60:
            print("missing:", sorted(WANT - seen), "| seen:", sorted(seen))
            print("\n".join(raw))
            print("services:", get(base + "/api/services"), get(base + "/api/v3/services"))
            return 1
        time.sleep(3)


if __name__ == "__main__":
    raise SystemExit(main())
