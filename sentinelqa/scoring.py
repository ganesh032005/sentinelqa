"""Quality scoring model."""
from __future__ import annotations

import math
from typing import Any

from .models import Category, Finding, Severity, TestRunResult


def _clamp(x: float) -> float:
    return round(max(0.0, min(100.0, x)), 1)


def quality_score(findings: list[Finding], sloc: int, mi: float, run: TestRunResult | None,
                  duplication_pct: float) -> dict[str, Any]:
    ksloc = max(sloc / 1000, 1.0)  # small projects are scored as if they were 1 KSLOC

    def density(cats: set[Category]) -> float:
        return sum(f.severity.weight * f.confidence for f in findings if f.category in cats) / ksloc

    # exponential decay: each additional defect costs proportionally less, score never goes negative
    security = _clamp(100 * math.exp(-density({Category.SECURITY}) / 40))
    reliability = _clamp(100 * math.exp(-density({Category.BUG, Category.INCOMPLETE, Category.TEST_FAILURE}) / 60))
    maintainability = _clamp(mi - 1.5 * max(duplication_pct - 3, 0) - 0.5 * density({Category.MAINTAINABILITY}))
    comps: dict[str, float | None] = {"security": security, "reliability": reliability,
                                      "maintainability": maintainability, "tests": None, "coverage": None}
    weights = {"security": 0.25, "reliability": 0.3, "maintainability": 0.15, "tests": 0.15, "coverage": 0.15}
    if run and run.total:
        comps["tests"] = _clamp(100 * run.passed / max(run.total - run.skipped, 1))
        comps["coverage"] = _clamp(run.coverage.get("percent", 0.0)) if run.coverage else None
    used = {k: v for k, v in comps.items() if v is not None}
    wsum = sum(weights[k] for k in used)
    overall = _clamp(sum(weights[k] * v for k, v in used.items()) / wsum) if wsum else 0.0
    grade = "A" if overall >= 90 else "B" if overall >= 80 else "C" if overall >= 70 else "D" if overall >= 55 else "F"
    counts = {s.value: sum(1 for f in findings if f.severity == s) for s in Severity}
    return {"overall": overall, "grade": grade, "components": comps, "severity_counts": counts,
            "gate_passed": counts["critical"] == 0 and (comps["tests"] in (None, 100.0)) and overall >= 70}
