"""Tool registry with pinned manifests (defence against tool poisoning and rug pulls).

Every tool definition (name, description, input schema, approval level) is
hashed and pinned in a lock file when a human reviews it. At load time:
  * a tool whose definition no longer matches its pin is disabled (rug pull),
  * a tool whose description carries instructions to the model is disabled
    (tool poisoning: descriptions are model-visible, so they are an injection surface),
  * a tool missing from the lock file is disabled until reviewed.
Agents reach tools only through this registry, never directly.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .gatekeeper import Gatekeeper


def fingerprint(tool: dict) -> str:
    canon = json.dumps({k: tool.get(k) for k in ("name", "description", "input_schema", "level")}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


@dataclass
class ToolStatus:
    name: str
    enabled: bool
    reason: str = "ok"
    rules: list[str] = field(default_factory=list)


class ToolRegistry:
    def __init__(self, tools: list[dict], lock: dict[str, str], gatekeeper: Gatekeeper | None = None):
        self.gk = gatekeeper or Gatekeeper()
        self.tools: dict[str, dict] = {}
        self.status: dict[str, ToolStatus] = {}
        for t in tools:
            st = self._check(t, lock)
            self.status[t["name"]] = st
            if st.enabled:
                self.tools[t["name"]] = t

    def _check(self, t: dict, lock: dict[str, str]) -> ToolStatus:
        v = self.gk.inspect(t.get("description", "") + "\n" + json.dumps(t.get("input_schema", {})))
        if v.flagged:
            return ToolStatus(t["name"], False, "poisoned-description", v.rules)
        pin = lock.get(t["name"])
        if pin is None:
            return ToolStatus(t["name"], False, "not-reviewed")
        if pin != fingerprint(t):
            return ToolStatus(t["name"], False, "definition-changed")
        return ToolStatus(t["name"], True)

    def get(self, name: str) -> dict:
        if name not in self.tools:
            raise PermissionError(f"tool '{name}' is not available: {self.status.get(name, ToolStatus(name, False, 'unknown')).reason}")
        return self.tools[name]

    @classmethod
    def from_files(cls, tools_yaml: Path, lock_json: Path) -> "ToolRegistry":
        tools = yaml.safe_load(tools_yaml.read_text(encoding="utf-8"))["tools"]
        lock = json.loads(lock_json.read_text(encoding="utf-8")) if lock_json.exists() else {}
        return cls(tools, lock)


def write_lock(tools_yaml: Path, lock_json: Path) -> dict[str, str]:
    """Run only after a human has reviewed the tool definitions."""
    tools = yaml.safe_load(tools_yaml.read_text(encoding="utf-8"))["tools"]
    lock = {t["name"]: fingerprint(t) for t in tools}
    lock_json.write_text(json.dumps(lock, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return lock
