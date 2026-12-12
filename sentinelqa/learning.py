"""Self-learning knowledge base.

The platform improves with use through two feedback loops:

1. Repair-strategy learning (automatic). Every sandbox-validated repair attempt is recorded as
   (failure signature, mutation kind) -> success/attempt. Candidate fixes are then ordered by their
   Bayesian success rate for that signature, so the search finds fixes in fewer sandbox runs over time.

2. Finding-precision learning (from developers). Developers mark findings as `confirmed` or
   `false_positive` in the dashboard. Each rule keeps a Beta(alpha, beta) posterior of its precision;
   the posterior mean scales finding confidence and rules that are consistently wrong in this codebase
   are auto-suppressed (still visible under "suppressed").
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .config import settings

_LOCK = threading.Lock()


class KnowledgeBase:
    def __init__(self, path: Path | None = None):
        self.path = path or (settings.data_dir / "knowledge.json")
        self.data: dict[str, Any] = {"repair": {}, "rules": {}, "history": []}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text()))
            except (json.JSONDecodeError, OSError):
                pass

    def save(self) -> None:
        with _LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1))
            tmp.replace(self.path)

    # ------------------------------------------------------------- repair learning
    @staticmethod
    def signature(exceptions: set[str]) -> str:
        return "+".join(sorted(exceptions)) or "none"

    def record_attempt(self, sig: str, kind: str, success: bool) -> None:
        bucket = self.data["repair"].setdefault(sig, {}).setdefault(kind, [0, 0])  # [successes, attempts]
        bucket[1] += 1
        if success:
            bucket[0] += 1

    def kind_score(self, sig: str) -> Any:
        table = self.data["repair"].get(sig, {})
        general: dict[str, list[int]] = {}
        for t in self.data["repair"].values():
            for k, (s, a) in t.items():
                g = general.setdefault(k, [0, 0])
                g[0] += s
                g[1] += a

        def score(kind: str) -> float:
            s, a = table.get(kind, [0, 0])
            gs, ga = general.get(kind, [0, 0])
            # Laplace-smoothed, signature-specific estimate backed off to the global estimate
            prior = (gs + 1) / (ga + 2)
            return (s + 2 * prior) / (a + 2)
        return score

    # ------------------------------------------------------------- finding precision learning
    def feedback(self, rule_id: str, verdict: str) -> dict[str, float]:
        r = self.data["rules"].setdefault(rule_id, {"confirmed": 0, "false_positive": 0})
        if verdict not in r:
            raise ValueError("verdict must be 'confirmed' or 'false_positive'")
        r[verdict] += 1
        self.save()
        return self.rule_precision(rule_id)

    def rule_precision(self, rule_id: str) -> dict[str, float]:
        r = self.data["rules"].get(rule_id, {"confirmed": 0, "false_positive": 0})
        a, b = r["confirmed"] + 1, r["false_positive"] + 1
        return {"precision": round(a / (a + b), 3), "samples": r["confirmed"] + r["false_positive"]}

    def is_suppressed(self, rule_id: str) -> bool:
        p = self.rule_precision(rule_id)
        return p["samples"] >= 5 and p["precision"] < 0.25

    def adjust(self, finding: dict[str, Any]) -> dict[str, Any]:
        p = self.rule_precision(finding["rule_id"])
        if p["samples"]:
            finding["confidence"] = round(min(1.0, finding["confidence"] * (0.5 + p["precision"])), 3)
            finding["learned_precision"] = p["precision"]
        finding["suppressed"] = self.is_suppressed(finding["rule_id"])
        return finding

    def stats(self) -> dict[str, Any]:
        repair = {sig: {k: {"success": s, "attempts": a, "rate": round(s / a, 2) if a else None}
                        for k, (s, a) in kinds.items()} for sig, kinds in self.data["repair"].items()}
        rules = {rid: self.rule_precision(rid) | {"suppressed": self.is_suppressed(rid)} for rid in self.data["rules"]}
        return {"repair_strategies": repair, "rule_precision": rules, "runs_learned_from": len(self.data["history"])}

    def log_run(self, entry: dict[str, Any]) -> None:
        self.data["history"] = (self.data["history"] + [entry])[-200:]
