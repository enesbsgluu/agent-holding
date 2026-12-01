"""Create or update the public demo Space at a pinned commit of this repository.

    HF_TOKEN=... GEMINI_API_KEY=... python deploy/hf-space/deploy.py --space <user>/agent-holding --ref <commit>

The Space builds deploy/hf-space/Dockerfile, which installs agent-holding from GitHub at --ref. Secrets go
to the Space's encrypted secret store through the Hub API; they are never written to a file. Without
GEMINI_API_KEY the demo answers with the offline model only.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", required=True, help="namespace/name")
    ap.add_argument("--ref", required=True, help="the agent-holding commit the Space installs")
    ap.add_argument("--wait", type=int, default=1800, help="seconds to wait for the build")
    a = ap.parse_args()
    from huggingface_hub import HfApi
    token = os.environ.get("HF_TOKEN")
    if not token:
        raise SystemExit("set HF_TOKEN")
    api = HfApi(token=token)
    api.create_repo(a.space, repo_type="space", space_sdk="docker", private=False, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        dockerfile = (HERE / "Dockerfile").read_text(encoding="utf-8").replace("ARG REF=main", f"ARG REF={a.ref}")
        (Path(d) / "Dockerfile").write_text(dockerfile, encoding="utf-8")
        (Path(d) / "README.md").write_text((HERE / "README.md").read_text(encoding="utf-8"), encoding="utf-8")
        api.upload_folder(folder_path=d, repo_id=a.space, repo_type="space", commit_message=f"agent-holding @ {a.ref[:12]}")
    if os.environ.get("GEMINI_API_KEY"):
        api.add_space_secret(a.space, "GEMINI_API_KEY", os.environ["GEMINI_API_KEY"])
    print(f"https://huggingface.co/spaces/{a.space}", flush=True)
    t0 = time.time()
    while time.time() - t0 < a.wait:
        stage = api.get_space_runtime(a.space).stage
        print(f"  {int(time.time() - t0)}s {stage}", flush=True)
        if stage == "RUNNING":
            return 0
        if stage in ("BUILD_ERROR", "RUNTIME_ERROR", "CONFIG_ERROR"):
            return 1
        time.sleep(30)
    return 1


if __name__ == "__main__":
    sys.exit(main())
