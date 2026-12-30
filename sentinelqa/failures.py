"""Failed-test analysis: locate the faulty function, explain the likely root cause."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .llm import LLMProvider
from .llm.prompts import FAILURE_SYSTEM, FAILURE_USER
from .models import Finding, FunctionInfo, ModuleInfo, TestCaseResult

FRAME = re.compile(r"^(?P<file>[^\s:][^:\n]*\.py):(?P<line>\d+): in (?P<func>[\w<>]+)", re.M)
EXC_LINE = re.compile(r"^E\s+(?P<exc>(?:\w+\.)*(?=[A-Z])\w*(?:Error|Exception|Exit|Interrupt|Failed|Warning|Failure))(?::\s*(?P<msg>.*))?$", re.M)
ASSERT_CMP = re.compile(r"^E\s+(?:AssertionError: .*\n)?E?\s*assert (?P<actual>.+?) (?P<op>==|!=|<=|>=|<|>|in|is) (?P<expected>.+)$", re.M)

CAUSES = {
    "ZeroDivisionError": "Division by a value that can be zero (typically the length of an empty collection or a "
                         "zero quantity) without a guard.",
    "IndexError": "Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence.",
    "KeyError": "Dictionary accessed with a key that may be missing; use .get() or validate input.",
    "NotImplementedError": "The function is a stub and has not been implemented yet.",
    "AttributeError": "An object (often None) lacks the attribute being used - a missing None check or wrong type.",
    "TypeError": "Value of the wrong type passed or returned (e.g. None used as a number, wrong argument count).",
    "UnboundLocalError": "A variable is read on a code path where it was never assigned.",
    "RecursionError": "Recursion without a reachable base case.",
    "NameError": "Reference to an undefined name - a typo or missing import.",
    "ValueError": "Invalid value reached a conversion or validation step.",
    "AssertionError": "The function returned a value different from the specification/expected behaviour - a logic "
                      "error such as a wrong operator, wrong constant or wrong boundary.",
    "Failed": "A generated robustness contract was violated (the function crashed on a boundary input).",
}


@dataclass
class FailureAnalysis:
    test: str
    test_file: str
    outcome: str
    exception: str
    message: str
    file: str | None
    symbol: str | None
    line: int | None
    root_cause: str
    explanation: str
    expected: str | None = None
    actual: str | None = None
    related_findings: list[str] = field(default_factory=list)
    confidence: float = 0.6
    source: str = "heuristic"

    def to_dict(self) -> dict:
        return asdict(self)


def _function_at(functions: list[FunctionInfo], file: str, line: int) -> FunctionInfo | None:
    best = None
    for fn in functions:
        if fn.file == file and fn.lineno <= line <= fn.end_lineno:
            if best is None or fn.lineno > best.lineno:
                best = fn
    return best


def _match_file(frame_file: str, known: set[str]) -> str | None:
    ff = frame_file.replace("\\", "/").lstrip("./")
    if ff in known:
        return ff
    for k in known:
        if ff.endswith("/" + k) or k.endswith("/" + ff):
            return k
    return None


def analyze_failures(cases: list[TestCaseResult], modules: list[ModuleInfo], findings: list[Finding],
                     tests_by_symbol: dict[str, list[str]], root: Path,
                     provider: LLMProvider | None = None) -> list[FailureAnalysis]:
    functions = [f for m in modules if not m.is_test for f in m.functions]
    src_files = {m.path for m in modules if not m.is_test}
    by_name: dict[str, list[FunctionInfo]] = {}
    for fn in functions:
        by_name.setdefault(fn.name, []).append(fn)
    test_to_symbol = {t: s for s, ts in tests_by_symbol.items() for t in ts}

    out: list[FailureAnalysis] = []
    llm_answers: dict[tuple, Any] = {}  # tests failing the same way in the same function share one LLM call
    for c in cases:
        if c.outcome not in ("failed", "error"):
            continue
        tb = c.traceback or ""
        msg = c.message or ""
        exc_m = list(EXC_LINE.finditer(tb))
        if exc_m:
            exception = exc_m[-1].group("exc").split(".")[-1]
        elif msg.lstrip().startswith("assert") or "AssertionError" in msg:
            exception = "AssertionError"
        else:
            head = re.match(r"\s*((?:\w+\.)*\w+)", msg)
            exception = head.group(1).split(".")[-1] if head else "Error"
        if msg.lstrip().startswith("assert") and exception not in CAUSES:
            exception = "AssertionError"
        if "crashed with" in msg:
            m2 = re.search(r"crashed with (\w+)", msg)
            exception = m2.group(1) if m2 else exception

        # 1) deepest frame inside project source (not a test file)
        target: FunctionInfo | None = None
        line: int | None = None
        for fr in reversed(list(FRAME.finditer(tb))):
            mf = _match_file(fr.group("file"), src_files)
            if mf:
                line = int(fr.group("line"))
                target = _function_at(functions, mf, line)
                if target:
                    break
        # 2) generated-test mapping
        if target is None and c.name in test_to_symbol:
            path, _, qual = test_to_symbol[c.name].partition("::")
            target = next((f for f in functions if f.file == path and f.qualname == qual), None)
        # 3) name heuristics from test name / failing source line
        if target is None:
            text = c.name + "\n" + tb
            hits = [fn for name, fns in by_name.items() if re.search(rf"\b{re.escape(name)}\b", text) for fn in fns
                    if fn.is_public]
            if hits:
                target = max(hits, key=lambda f: len(f.name))

        expected = actual = None
        am = ASSERT_CMP.search(tb)
        if am and am.group("op") == "==":
            actual, expected = am.group("actual").strip()[:200], am.group("expected").strip()[:200]
        related = [f.fingerprint for f in findings if target and f.file == target.file and f.symbol == target.qualname]
        related_titles = [f.title for f in findings if target and f.file == target.file and f.symbol == target.qualname
                          and f.category.value in ("bug", "security", "incomplete")]
        cause = CAUSES.get(exception, f"Unhandled {exception}.")
        expl = cause
        if expected is not None:
            expl = (f"`{target.qualname if target else 'the function'}` produced {actual} but the test expects "
                    f"{expected}. {cause}")
        if related_titles:
            expl += " Static analysis flagged the same function: " + "; ".join(sorted(set(related_titles))) + "."
        fa = FailureAnalysis(
            test=c.nodeid, test_file=c.file, outcome=c.outcome, exception=exception, message=msg[:500],
            file=target.file if target else None, symbol=target.qualname if target else None,
            line=line or (target.lineno if target else None), root_cause=cause, explanation=expl,
            expected=expected, actual=actual, related_findings=related,
            confidence=0.85 if line and target else (0.65 if target else 0.3),
        )
        if provider and provider.available and target:
            key = (target.file, target.qualname, exception)
            if key not in llm_answers:
                llm_answers[key] = provider.complete_json(FAILURE_SYSTEM, FAILURE_USER.format(
                    nodeid=c.nodeid, message=msg[:800], traceback=tb[-2500:], file=target.file,
                    symbol=target.qualname, source=target.source[:6000]), max_tokens=1800, purpose="failure analysis",
                    target=f"{target.file}::{target.qualname}")
            data = llm_answers[key]
            if isinstance(data, dict) and data.get("root_cause"):
                fa.root_cause = str(data["root_cause"])[:600]
                fa.explanation = str(data.get("explanation", fa.explanation))[:2000]
                fa.source = "llm"
                fa.confidence = float(data.get("confidence", 0.75) or 0.75)
                if isinstance(data.get("faulty_line"), int):
                    fa.line = data["faulty_line"]
        out.append(fa)
    return out
