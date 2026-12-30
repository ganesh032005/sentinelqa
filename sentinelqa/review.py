"""LLM-assisted semantic review for logical errors and security weaknesses."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from .config import settings
from .llm import LLMProvider
from .llm.prompts import REVIEW_SYSTEM, REVIEW_USER
from .models import Category, Finding, FunctionInfo, Severity

log = logging.getLogger("sentinelqa.review")
_SEV = {s.value: s for s in Severity}


def rank_functions(functions: list[FunctionInfo], findings: list[Finding]) -> list[FunctionInfo]:
    """Prioritise review budget: complex, flagged, security-relevant functions first."""
    flagged: dict[tuple[str, str], int] = {}
    for f in findings:
        if f.symbol:
            flagged[(f.file, f.symbol)] = flagged.get((f.file, f.symbol), 0) + f.severity.weight
    risky_words = ("sql", "query", "exec", "auth", "login", "password", "token", "path", "file", "parse",
                   "load", "pay", "transfer", "withdraw", "price", "discount", "calc")

    def score(fn: FunctionInfo) -> float:
        s = fn.complexity * 1.5 + flagged.get((fn.file, fn.qualname), 0) * 2 + min(fn.loc, 80) / 10
        if any(w in fn.name.lower() for w in risky_words):
            s += 5
        return s

    return sorted(functions, key=score, reverse=True)


def review_functions(provider: LLMProvider, functions: list[FunctionInfo],
                     static_findings: list[Finding]) -> list[Finding]:
    if not provider.available:
        return []
    candidates = [f for f in rank_functions(functions, static_findings) if f.loc >= 2][: settings.llm_max_functions]
    hints_by_fn: dict[tuple[str, str], list[str]] = {}
    for f in static_findings:
        if f.symbol:
            hints_by_fn.setdefault((f.file, f.symbol), []).append(f.title)

    def one(fn: FunctionInfo) -> list[Finding]:
        user = REVIEW_USER.format(file=fn.file, symbol=fn.qualname, line=fn.lineno,
                                  hints=", ".join(hints_by_fn.get((fn.file, fn.qualname), [])) or "none",
                                  source=fn.source[:8000])
        data = provider.complete_json(REVIEW_SYSTEM, user, max_tokens=1500, purpose="review",
                                      target=f"{fn.file}::{fn.qualname}")
        out: list[Finding] = []
        if not isinstance(data, list):
            return out
        for item in data[:8]:
            if not isinstance(item, dict):
                continue
            try:
                line = int(item.get("line") or fn.lineno)
            except (TypeError, ValueError):
                line = fn.lineno
            line = min(max(line, fn.lineno), fn.end_lineno)
            conf = float(item.get("confidence", 0.6) or 0.6)
            if conf < 0.4:
                provider.stats.add_suggestion("finding", f"{fn.file}::{fn.qualname}", False,
                                              f"model confidence {conf} is below 0.4", str(item.get("title", "")))
                continue
            out.append(Finding(
                rule_id="LLM001" if item.get("category") != "security" else "LLM002",
                title=str(item.get("title", "Potential defect"))[:120],
                message=str(item.get("explanation", ""))[:2000],
                file=fn.file, line=line, symbol=fn.qualname,
                severity=_SEV.get(str(item.get("severity", "medium")).lower(), Severity.MEDIUM),
                category=Category.SECURITY if item.get("category") == "security" else Category.BUG,
                source="llm", recommendation=str(item.get("recommendation", ""))[:1000] or None,
                confidence=conf, cwe=item.get("cwe") or None,
            ))
        return out

    results: list[Finding] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for chunk in pool.map(one, candidates):
            results.extend(chunk)
    return results


def dedupe(findings: list[Finding]) -> list[Finding]:
    """Drop LLM findings that duplicate a static finding on the same line/symbol."""
    seen: set[tuple[str, int, str]] = set()
    static_keys = {(f.file, f.line) for f in findings if f.source != "llm"}
    out = []
    for f in findings:
        key = (f.file, f.line, f.title.lower())
        if key in seen:
            continue
        if f.source == "llm" and (f.file, f.line) in static_keys and f.confidence < 0.8:
            continue
        seen.add(key)
        out.append(f)
    return out
