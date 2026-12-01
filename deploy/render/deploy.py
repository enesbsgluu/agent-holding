"""Create (or redeploy) the public demo on Render's free plan through the Render API.

    RENDER_API_KEY=... GEMINI_API_KEY=... python deploy/render/deploy.py

The service builds deploy/render/Dockerfile from the public GitHub repository and redeploys on every push
to main. GEMINI_API_KEY goes to the service's environment through the API and is never written to a file;
without it the demo answers with the offline model only.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

API = "https://api.render.com/v1"
NAME = "agent-holding-demo"
REPO = "https://github.com/enesbsgluu/agent-holding"


def call(method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {os.environ['RENDER_API_KEY']}",
                                          "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:500]


def main() -> int:
    if not os.environ.get("RENDER_API_KEY"):
        raise SystemExit("set RENDER_API_KEY")
    code, owners = call("GET", "/owners?limit=20")
    if code != 200 or not owners:
        raise SystemExit(f"owners: {code} {owners}")
    owner = owners[0]["owner"]["id"]
    code, found = call("GET", f"/services?name={NAME}&limit=20")
    service = next((s["service"] for s in found if s["service"]["name"] == NAME), None) if code == 200 else None
    env = [{"key": "DEMO_LIVE_DAILY_CAP", "value": "300"}]
    if os.environ.get("GEMINI_API_KEY"):
        env.append({"key": "GEMINI_API_KEY", "value": os.environ["GEMINI_API_KEY"]})
    if service is None:
        code, res = call("POST", "/services", {
            "type": "web_service", "name": NAME, "ownerId": owner, "repo": REPO, "branch": "main", "autoDeploy": "yes",
            "envVars": env,
            "serviceDetails": {"runtime": "docker", "plan": "free", "region": "frankfurt", "healthCheckPath": "/healthz",
                               "envSpecificDetails": {"dockerfilePath": "./deploy/render/Dockerfile", "dockerContext": "."}},
        })
        if code not in (200, 201):
            raise SystemExit(f"create: {code} {res}")
        service = res["service"]
        print("created", service["id"], flush=True)
    else:
        for e in env:
            call("PUT", f"/services/{service['id']}/env-vars/{e['key']}", {"value": e["value"]})
        call("POST", f"/services/{service['id']}/deploys", {})
        print("redeploying", service["id"], flush=True)
    url = service.get("serviceDetails", {}).get("url")
    t0 = time.time()
    while time.time() - t0 < 1800:
        code, deploys = call("GET", f"/services/{service['id']}/deploys?limit=1")
        status = deploys[0]["deploy"]["status"] if code == 200 and deploys else f"? {code}"
        print(f"  {int(time.time() - t0)}s {status}", flush=True)
        if status == "live":
            print(url or service.get("dashboardUrl"))
            return 0
        if status in ("build_failed", "update_failed", "canceled", "deactivated", "pre_deploy_failed"):
            return 1
        time.sleep(20)
    return 1


if __name__ == "__main__":
    sys.exit(main())
