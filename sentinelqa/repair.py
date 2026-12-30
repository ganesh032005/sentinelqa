"""Fix suggestion & verification engine.

Strategies (in order):
  1. rule     - deterministic AST-guided rewrites for well-understood defect patterns
                (mutable defaults, off-by-one ranges, SQL string building, eval, == None, ...)
  2. llm      - the LLM proposes a corrected function (when a provider is configured)
  3. mutation - generate-and-validate program repair: small semantic mutations around the
                suspicious lines (operator swaps, +/-1 bounds, boolean swaps, empty-input guards),
                each validated in the sandbox against the failing tests and the full suite.

Every candidate is applied ONLY to a scratch copy of the project. A fix is reported as `verified`
only if its target tests now pass AND no previously-passing test regresses.
The original/production code is never modified; users approve fixes and export a patch.
"""
from __future__ import annotations

import ast
import difflib
import logging
import re
import shutil
import tempfile
import textwrap
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import settings
from .failures import FailureAnalysis
from .learning import KnowledgeBase
from .llm import LLMProvider
from .llm.prompts import FIX_SYSTEM, FIX_USER
from .models import Finding, FixSuggestion, FunctionInfo, ModuleInfo, TestRunResult
from .sandbox import BaseSandbox, ExecutionPermit

log = logging.getLogger("sentinelqa.repair")

Edit = tuple[int, int, int, int, str]  # (line, col, end_line, end_col, replacement) 1-based lines, char cols


# =========================================================================== text helpers
def _char_col(line: str, byte_col: int) -> int:
    return len(line.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))


def apply_edits(src: str, edits: list[Edit]) -> str:
    lines = src.splitlines(keepends=True)
    offsets = [0]
    for l in lines:
        offsets.append(offsets[-1] + len(l))

    def pos(line: int, col: int) -> int:
        return offsets[line - 1] + col

    out = src
    for line, col, eline, ecol, rep in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        a, b = pos(line, col), pos(eline, ecol)
        out = out[:a] + rep + out[b:]
    return out


def node_span(src_lines: list[str], node: ast.AST) -> tuple[int, int, int, int]:
    l, el = node.lineno, node.end_lineno  # type: ignore[attr-defined]
    return (l, _char_col(src_lines[l - 1], node.col_offset), el,  # type: ignore[attr-defined]
            _char_col(src_lines[el - 1], node.end_col_offset))  # type: ignore[attr-defined]


def node_text(src_lines: list[str], node: ast.AST) -> str:
    l, c, el, ec = node_span(src_lines, node)
    if l == el:
        return src_lines[l - 1][c:ec]
    parts = [src_lines[l - 1][c:]] + src_lines[l:el - 1] + [src_lines[el - 1][:ec]]
    return "\n".join(parts)


def function_bounds(file_text: str, fn: FunctionInfo) -> tuple[int, int]:
    """Start line (incl. decorators) and end line of a function in the current file text."""
    tree = ast.parse(file_text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == fn.name and \
                abs(node.lineno - fn.lineno) < 200:
            start = min([d.lineno for d in node.decorator_list] + [node.lineno])
            return start, node.end_lineno or node.lineno
    return fn.lineno, fn.end_lineno


def extract_function(file_text: str, fn: FunctionInfo) -> tuple[str, str, int, int]:
    s, e = function_bounds(file_text, fn)
    lines = file_text.splitlines()
    block = "\n".join(lines[s - 1:e])
    indent = re.match(r"\s*", lines[s - 1]).group(0)
    return textwrap.dedent(block), indent, s, e


def replace_function(file_text: str, start: int, end: int, new_func: str, indent: str) -> str:
    lines = file_text.splitlines()
    body = textwrap.indent(textwrap.dedent(new_func).strip("\n"), indent).splitlines()
    trailing = "\n" if file_text.endswith("\n") else ""
    return "\n".join(lines[:start - 1] + body + lines[end:]) + trailing


def ensure_import(file_text: str, module: str) -> str:
    if re.search(rf"^\s*import {re.escape(module)}\b", file_text, re.M):
        return file_text
    lines = file_text.splitlines()
    idx = 0
    try:
        tree = ast.parse(file_text)
        body = tree.body
        if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
            idx = body[0].end_lineno or 0
        for n in body:
            if isinstance(n, ast.ImportFrom) and n.module == "__future__":
                idx = n.end_lineno or idx
    except SyntaxError:
        pass
    lines.insert(idx, f"import {module}")
    return "\n".join(lines) + ("\n" if file_text.endswith("\n") else "")


def unified_diff(path: str, before: str, after: str) -> str:
    return "".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                        fromfile=f"a/{path}", tofile=f"b/{path}", n=2))


def _parses(src: str) -> bool:
    try:
        ast.parse(src)
        return True
    except SyntaxError:
        return False


# =========================================================================== rule-based fixes (function level)
def _body_insert_point(src_lines: list[str], func: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[int, str]:
    body = func.body
    first = body[0]
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str) \
            and len(body) > 1:
        first = body[1]
    indent = re.match(r"\s*", src_lines[first.lineno - 1]).group(0)
    return first.lineno, indent


def fix_mutable_default(src: str) -> tuple[str, str] | None:
    tree = ast.parse(src)
    func = tree.body[0]
    assert isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef))
    lines = src.splitlines()
    a = func.args
    pos = a.posonlyargs + a.args
    pairs = list(zip(pos[len(pos) - len(a.defaults):], a.defaults)) + \
        [(k, d) for k, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
    edits: list[Edit] = []
    inits: list[str] = []
    for arg, d in pairs:
        if isinstance(d, (ast.List, ast.Dict, ast.Set)) or (
                isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id in {"list", "dict", "set"}):
            edits.append((*node_span(lines, d), "None"))
            inits.append(f"if {arg.arg} is None:\n    {arg.arg} = {node_text(lines, d)}")
            if arg.annotation is not None and "None" not in node_text(lines, arg.annotation) \
                    and "Optional" not in node_text(lines, arg.annotation):
                ann = node_text(lines, arg.annotation)
                edits.append((*node_span(lines, arg.annotation), f"{ann} | None"))
    if not edits:
        return None
    line, indent = _body_insert_point(lines, func)
    block = textwrap.indent("\n".join(inits), indent) + "\n"
    edits.append((line, 0, line, 0, block))
    return apply_edits(src, edits), "Replace mutable default argument(s) with None and create a fresh object per call"


def fix_eq_none(src: str) -> tuple[str, str] | None:
    lines = src.splitlines()
    edits: list[Edit] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)) \
                and isinstance(node.comparators[0], ast.Constant) and node.comparators[0].value is None:
            left = node_text(lines, node.left)
            edits.append((*node_span(lines, node), f"{left} {'is' if isinstance(node.ops[0], ast.Eq) else 'is not'} None"))
    return (apply_edits(src, edits), "Use identity comparison with None") if edits else None


def fix_is_literal(src: str) -> tuple[str, str] | None:
    lines = src.splitlines()
    edits: list[Edit] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Is, ast.IsNot)) \
                and isinstance(node.comparators[0], ast.Constant) and \
                isinstance(node.comparators[0].value, (int, str, float, bytes)) and \
                not isinstance(node.comparators[0].value, bool):
            op = "==" if isinstance(node.ops[0], ast.Is) else "!="
            edits.append((*node_span(lines, node), f"{node_text(lines, node.left)} {op} {node_text(lines, node.comparators[0])}"))
    return (apply_edits(src, edits), "Compare values with == instead of identity") if edits else None


def fix_off_by_one(src: str) -> tuple[str, str] | None:
    lines = src.splitlines()
    edits: list[Edit] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range" and node.args:
            for arg in node.args[:2]:
                if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add) and isinstance(arg.left, ast.Call) and \
                        isinstance(arg.left.func, ast.Name) and arg.left.func.id == "len" and \
                        isinstance(arg.right, ast.Constant) and arg.right.value == 1:
                    edits.append((*node_span(lines, arg), node_text(lines, arg.left)))
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Call) and \
                isinstance(node.slice.func, ast.Name) and node.slice.func.id == "len":
            edits.append((*node_span(lines, node.slice), "-1"))
    return (apply_edits(src, edits), "Fix off-by-one index/range bound") if edits else None


def fix_bare_except(src: str) -> tuple[str, str] | None:
    lines = src.splitlines()
    edits: list[Edit] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            l = lines[node.lineno - 1]
            c = _char_col(l, node.col_offset)
            m = re.match(r"except\s*:", l[c:])
            if m:
                edits.append((node.lineno, c, node.lineno, c + m.end(), "except Exception:"))
    return (apply_edits(src, edits), "Catch Exception instead of using a bare except") if edits else None


def fix_iter_mutation(src: str) -> tuple[str, str] | None:
    lines = src.splitlines()
    edits: list[Edit] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.For) and isinstance(node.iter, ast.Name):
            t = node.iter.id
            for sub in ast.walk(ast.Module(body=node.body, type_ignores=[])):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and \
                        isinstance(sub.func.value, ast.Name) and sub.func.value.id == t and \
                        sub.func.attr in {"remove", "append", "insert", "pop", "clear", "extend"}:
                    edits.append((*node_span(lines, node.iter), f"list({t})"))
                    break
    return (apply_edits(src, edits), "Iterate over a copy of the collection being modified") if edits else None


def fix_eval(src: str) -> tuple[str, str, list[str]] | None:
    lines = src.splitlines()
    edits: list[Edit] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "eval":
            edits.append((*node_span(lines, node.func), "ast.literal_eval"))
    return (apply_edits(src, edits), "Replace eval() with ast.literal_eval()", ["ast"]) if edits else None


def fix_sql_injection(src: str, placeholder: str) -> tuple[str, str] | None:
    lines = src.splitlines()
    edits: list[Edit] = []
    for node in ast.walk(ast.parse(src)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and
                node.func.attr in {"execute", "executemany"} and len(node.args) == 1 and
                isinstance(node.args[0], ast.JoinedStr)):
            continue
        parts, params = [], []
        values = node.args[0].values
        for i, v in enumerate(values):
            if isinstance(v, ast.Constant):
                parts.append(str(v.value))
            elif isinstance(v, ast.FormattedValue):
                # strip quotes that wrapped the interpolation: '...{x}...'
                if parts and parts[-1].endswith(("'", '"')) and i + 1 < len(values) and \
                        isinstance(values[i + 1], ast.Constant) and str(values[i + 1].value).startswith(parts[-1][-1]):
                    parts[-1] = parts[-1][:-1]
                    values_next = values[i + 1]
                    values_next.value = str(values_next.value)[1:]  # type: ignore[attr-defined]
                parts.append(placeholder)
                params.append(node_text(lines, v.value))
        if not params:
            continue
        query = "".join(parts)
        tuple_src = "(" + ", ".join(params) + ("," if len(params) == 1 else "") + ")"
        edits.append((*node_span(lines, node.args[0]), f"{query!r}, {tuple_src}"))
    return (apply_edits(src, edits), "Use a parameterised SQL query instead of string interpolation") if edits else None


RULE_FIXERS = {
    "SQA003": fix_mutable_default, "SQA009": fix_eq_none, "SQA014": fix_is_literal, "SQA013": fix_off_by_one,
    "SQA001": fix_bare_except, "SQA024": fix_iter_mutation,
}


# =========================================================================== mutation candidates
_CMP_SWAPS = {"<": ["<="], "<=": ["<"], ">": [">="], ">=": [">"], "==": ["!="], "!=": ["=="]}
_BIN_SWAPS = {"+": ["-"], "-": ["+"], "*": ["/"], "/": ["*", "//"], "//": ["/"], "%": ["//"]}
_OP_TOKEN = re.compile(r"<=|>=|==|!=|//|<|>|\+|-|\*|/|%")


def _swap_in_gap(lines: list[str], left: ast.AST, right: ast.AST, swaps: dict[str, list[str]]) -> list[tuple[Edit, str]]:
    if left.end_lineno != right.lineno:  # type: ignore[attr-defined]
        return []
    ln = right.lineno  # type: ignore[attr-defined]
    line = lines[ln - 1]
    a, b = _char_col(line, left.end_col_offset), _char_col(line, right.col_offset)  # type: ignore[attr-defined]
    gap = line[a:b]
    m = _OP_TOKEN.search(gap)
    if not m or m.group(0) not in swaps:
        return []
    out = []
    for rep in swaps[m.group(0)]:
        out.append(((ln, a + m.start(), ln, a + m.end(), rep), f"`{m.group(0)}` -> `{rep}` on line {{line}}|op:{m.group(0)}->{rep}"))
    return out


def _default_for(returns: str | None) -> str | None:
    if not returns:
        return None
    r = returns.replace(" ", "")
    if r in {"float"}:
        return "0.0"
    if r in {"int"}:
        return "0"
    if r in {"str"}:
        return "''"
    if r.startswith(("list", "List")):
        return "[]"
    if r.startswith(("dict", "Dict")):
        return "{}"
    if "None" in r or r.startswith("Optional"):
        return "None"
    return None


def mutation_candidates(src: str, fn: FunctionInfo, line_offset: int, focus_lines: set[int],
                        exceptions: set[str], limit: int,
                        kind_score: Callable[[str], float] | None = None) -> list[tuple[str, str, str]]:
    """Return (mutated_source, description, kind) ordered by suspiciousness and learned success rate."""
    lines = src.splitlines()
    tree = ast.parse(src)
    func = tree.body[0]
    offset = line_offset  # dedented line + offset == line in the file
    cands: list[tuple[int, Edit, str]] = []

    def prio(node: ast.AST) -> int:
        return 0 if (node.lineno + offset) in focus_lines else 1  # type: ignore[attr-defined]

    for node in ast.walk(func):
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            for e, d in _swap_in_gap(lines, node.left, node.comparators[0], _CMP_SWAPS):
                cands.append((prio(node), e, d.format(line=node.lineno + offset)))
        elif isinstance(node, ast.BinOp):
            for e, d in _swap_in_gap(lines, node.left, node.right, _BIN_SWAPS):
                cands.append((prio(node) + 1, e, d.format(line=node.lineno + offset)))
        elif isinstance(node, ast.BoolOp) and len(node.values) == 2:
            l, r = node.values
            if l.end_lineno == r.lineno:  # type: ignore[attr-defined]
                line = lines[r.lineno - 1]
                a, b = _char_col(line, l.end_col_offset), _char_col(line, r.col_offset)  # type: ignore[attr-defined]
                gap = line[a:b]
                tok = "and" if isinstance(node.op, ast.And) else "or"
                i = gap.find(tok)
                if i >= 0:
                    rep = "or" if tok == "and" else "and"
                    cands.append((prio(node), (r.lineno, a + i, r.lineno, a + i + len(tok), rep),
                                  f"`{tok}` -> `{rep}` on line {node.lineno + offset}|bool:{tok}->{rep}"))
        elif isinstance(node, ast.Constant) and type(node.value) in (int, float) and not isinstance(node.value, bool):
            v = node.value
            span = node_span(lines, node)
            if span[0] != span[2]:
                continue
            for nv in ([v + 1, v - 1] if isinstance(v, int) else []) + ([v * 100, v / 100] if isinstance(v, (int, float)) and 0 < v < 1 else []):
                if isinstance(v, int) and nv < 0 and v >= 0:
                    continue
                cands.append((prio(node) + 1, (*span, repr(nv)), f"constant {v!r} -> {nv!r} on line {node.lineno + offset}|const:{'+' if nv > v else '-'}"))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range" and node.args:
            arg = node.args[1] if len(node.args) >= 2 else node.args[0]
            span = node_span(lines, arg)
            txt = node_text(lines, arg)
            for delta in (" + 1", " - 1"):
                cands.append((prio(node), (*span, f"{txt}{delta}"), f"range bound `{txt}` -> `{txt}{delta}` on line {node.lineno + offset}|range:{delta.strip()}"))

    # guard template for crashes on empty / zero input
    if exceptions & {"ZeroDivisionError", "IndexError", "Failed", "ValueError"}:
        default = _default_for(fn.returns)
        params = [a for a in fn.args if a not in {"self", "cls"}]
        seq_params = [a for a in params if (fn.annotations.get(a, "").startswith(("list", "List", "Sequence", "dict", "str", "tuple")))]
        if default is not None and seq_params:
            ln, indent = _body_insert_point(lines, func)  # type: ignore[arg-type]
            for p in seq_params[:2]:
                guard = f"{indent}if not {p}:\n{indent}    return {default}\n"
                cands.append((0, (ln, 0, ln, 0, guard), f"add empty-input guard: return {default} when `{p}` is empty|guard:empty"))

    ks = kind_score or (lambda k: 0.0)
    cands.sort(key=lambda c: (c[0], -ks(c[2].rsplit("|", 1)[-1])))
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for _, e, raw in cands:
        desc, _, kind = raw.rpartition("|")
        new = apply_edits(src, [e])
        if new in seen or not _parses(new):
            continue
        seen.add(new)
        out.append((new, desc, kind))
        if len(out) >= limit:
            break
    return out


def compose_fixes(original: str, fixes: list[dict]) -> tuple[str, list[str]]:
    """Apply an arbitrary subset of fixes to the ORIGINAL text. Returns (text, conflicting fix ids)."""
    text, conflicts = original, []
    for f in fixes:
        before, after = f.get("before_snippet", ""), f.get("after_snippet", "")
        if before and text.count(before) == 1:
            text = text.replace(before, after)
            for imp in f.get("imports", []):
                text = ensure_import(text, imp)
        else:
            conflicts.append(f["fix_id"])
    return text, conflicts


# =========================================================================== engine
def pytest_id(workspace: Path, nodeid: str) -> str | None:
    """Convert junit 'pkg.mod.Class::test' to a pytest node id 'pkg/mod.py::Class::test'."""
    cls, _, name = nodeid.partition("::")
    parts = cls.split(".")
    for i in range(len(parts), 0, -1):
        path = "/".join(parts[:i]) + ".py"
        if (workspace / path).exists():
            return "::".join([path, *parts[i:], name])
    return None


@dataclass
class _Verification:
    ok: bool                 # no regressions and at least one target fixed (or no targets)
    complete: bool           # every target test passes
    target_passed: int
    target_total: int
    fixed: list[str]
    regressions: list[str]
    run: TestRunResult | None


def _explain(v: _Verification, targets: list[str]) -> str:
    """Say in one line why the sandbox accepted or rejected a candidate."""
    if v.ok:
        return f"passes {v.target_passed}/{v.target_total} target tests, no regressions"
    if v.regressions:
        return f"broke {len(v.regressions)} test(s) that passed before: {', '.join(v.regressions[:5])}"
    failing = [c for c in (v.run.cases if v.run else []) if c.outcome in ("failed", "error")
               and (c.nodeid in targets or c.nodeid == "<collection>")]
    detail = "; ".join(f"{c.nodeid.split('::')[-1]}: {(c.message or '').splitlines()[0][:160] if c.message else c.outcome}"
                       for c in failing[:5])
    return f"no improvement, {v.target_passed}/{v.target_total} target tests pass. {detail}".strip()


class RepairEngine:
    def __init__(self, workspace: Path, sandbox: BaseSandbox, permit: ExecutionPermit,
                 provider: LLMProvider | None, baseline: TestRunResult, modules: list[ModuleInfo],
                 findings: list[Finding], failures: list[FailureAnalysis], kb: KnowledgeBase | None = None):
        self.kb = kb or KnowledgeBase()
        self.workspace = workspace
        self.sandbox, self.permit, self.provider = sandbox, permit, provider
        self.baseline = baseline
        self.baseline_failing = {c.nodeid for c in baseline.cases if c.outcome in ("failed", "error")}
        self.modules = modules
        self.findings = findings
        self.failures = failures
        self.functions = {(f.file, f.qualname): f for m in modules if not m.is_test for f in m.functions}
        self.scratch = Path(tempfile.mkdtemp(prefix="sentinel_repair_"))
        shutil.copytree(workspace, self.scratch, dirs_exist_ok=True)
        self.sandbox_runs = 0
        self.log: list[str] = []

    def close(self) -> None:
        shutil.rmtree(self.scratch, ignore_errors=True)

    # ------------------------------------------------------------------ verification
    def _verify(self, rel: str, new_text: str, targets: list[str], min_passed: int = 0) -> _Verification:
        """Validate a candidate file in the sandbox.

        Stage 1 runs only the target (failing) tests - cheap rejection of useless candidates.
        Stage 2 runs the whole suite to detect regressions against the baseline.
        """
        path = self.scratch / rel
        original = path.read_text()
        path.write_text(new_text)
        try:
            tgt_ids = [t for t in (pytest_id(self.scratch, n) for n in targets) if t]
            passed = 0
            if tgt_ids:
                self.sandbox_runs += 1
                r = self.sandbox.run(self.scratch, self.permit, label="candidate", targets=tgt_ids, coverage=False,
                                     timeout=min(settings.test_timeout_s, 60))
                passed = sum(1 for c in r.cases if c.outcome == "passed")
                if passed <= min_passed or not r.cases:
                    return _Verification(False, False, passed, len(tgt_ids), [], [], r)
            self.sandbox_runs += 1
            full = self.sandbox.run(self.scratch, self.permit, label="regression-check", coverage=False)
            failing_now = {c.nodeid for c in full.cases if c.outcome in ("failed", "error")}
            regressions = sorted(failing_now - self.baseline_failing)
            fixed = sorted(self.baseline_failing - failing_now)
            target_set = set(targets)
            complete = not (target_set & failing_now)
            ok = not regressions and (bool(fixed) or not targets)
            return _Verification(ok, ok and complete, len(target_set - failing_now), len(target_set), fixed,
                                 regressions, full)
        finally:
            path.write_text(original)

    def _suggestion(self, rel: str, symbol: str | None, before: str, after: str, desc: str, strategy: str,
                    findings: list[Finding], tests: list[str], v: _Verification | None,
                    before_snippet: str = "", after_snippet: str = "", imports: list[str] | None = None
                    ) -> FixSuggestion:
        return FixSuggestion(
            before_snippet=before_snippet, after_snippet=after_snippet, imports=imports or [],
            fix_id=uuid.uuid4().hex[:10], file=rel, symbol=symbol, description=desc,
            diff=unified_diff(rel, before, after), original=before, patched=after, strategy=strategy,
            related_findings=[f.fingerprint for f in findings], related_tests=tests,
            verified=None if v is None else v.ok,
            verification={} if v is None else {"fixed_tests": v.fixed, "regressions": v.regressions,
                                               "target_passed": v.target_passed, "target_total": v.target_total,
                                               "complete": v.complete},
        )

    # ------------------------------------------------------------------ main loop
    def run(self, max_candidates: int | None = None) -> list[FixSuggestion]:
        max_candidates = max_candidates or settings.repair_max_candidates
        suggestions: list[FixSuggestion] = []
        try:
            groups: dict[tuple[str, str], dict] = {}
            for f in self.findings:
                if f.symbol and (f.file, f.symbol) in self.functions and f.source in ("static", "llm"):
                    groups.setdefault((f.file, f.symbol), {"findings": [], "failures": []})["findings"].append(f)
            for fa in self.failures:
                if fa.file and fa.symbol and (fa.file, fa.symbol) in self.functions:
                    groups.setdefault((fa.file, fa.symbol), {"findings": [], "failures": []})["failures"].append(fa)

            # functions with failing tests first
            order = sorted(groups.items(), key=lambda kv: (-len(kv[1]["failures"]), kv[0]))
            for (rel, symbol), g in order:
                s = self._repair_function(rel, symbol, g["findings"], g["failures"], max_candidates)
                if s:
                    suggestions.append(s)
                    if s.verified:
                        # keep verified fix in scratch so later fixes are validated on top of it
                        (self.scratch / rel).write_text(s.patched)
                        self.baseline_failing -= set(s.verification.get("fixed_tests", []))
            suggestions.extend(self._module_level_fixes())
        finally:
            self.kb.save()
            self.close()
        return suggestions

    def _repair_function(self, rel: str, symbol: str, findings: list[Finding], failures: list[FailureAnalysis],
                         max_candidates: int) -> FixSuggestion | None:
        fn = self.functions[(rel, symbol)]
        file_text = (self.scratch / rel).read_text()
        src, indent, start, end = extract_function(file_text, fn)
        targets = sorted({fa.test for fa in failures})
        steps: list[str] = []
        strategy = "rule"
        imports: list[str] = []
        current = src

        # 1) deterministic rule fixes
        rules = {f.rule_id for f in findings}
        for rule, fixer in RULE_FIXERS.items():
            if rule in rules:
                try:
                    r = fixer(current)
                except Exception as e:  # never let a fixer crash the pipeline
                    log.debug("fixer %s failed: %s", rule, e)
                    r = None
                if r and _parses(r[0]):
                    current, desc = r[0], r[1]
                    steps.append(desc)
        if "SQA004" in rules:
            r2 = fix_eval(current)
            if r2:
                current, desc, imps = r2
                steps.append(desc)
                imports += imps
        if "SQA006" in rules:
            ph = "?" if "sqlite3" in file_text else "%s"
            r3 = fix_sql_injection(current, ph)
            if r3:
                current, desc = r3
                steps.append(desc)

        def build(func_src: str) -> str:
            t = replace_function(file_text, start, end, func_src, indent)
            for imp in imports:
                t = ensure_import(t, imp)
            return t

        best: _Verification | None = None
        if current != src:
            v = self._verify(rel, build(current), targets)
            if v.ok:
                best = v
            elif not targets or v.regressions:
                current, steps = src, []  # rule rewrite rejected: it broke something
            else:
                best = v  # behaviour-neutral hardening; keep but keep searching

        def done() -> bool:
            return best is not None and best.complete

        # 2) LLM proposes a corrected function
        if targets and not done() and self.provider and self.provider.available:
            issues = "\n".join([f"- {fa.exception}: {fa.explanation}" for fa in failures[:5]] +
                               [f"- {f.title}: {f.message}" for f in findings[:5]])
            data = self.provider.complete_json(FIX_SYSTEM, FIX_USER.format(
                symbol=symbol, file=rel, issues=issues, source=current), max_tokens=2500,
                purpose="fix", target=f"{rel}::{symbol}")
            cand = data.get("fixed_function") if isinstance(data, dict) else None

            def note(accepted: bool, reason: str) -> None:
                self.provider.stats.add_suggestion("fix", f"{rel}::{symbol}", accepted, reason, str(cand or data))

            if data is not None and not (isinstance(cand, str) and cand):
                note(False, "reply had no `fixed_function` field")
            elif cand and not _parses(textwrap.dedent(cand)):
                note(False, "proposed function is not valid Python")
            elif cand:
                vv = self._verify(rel, build(textwrap.dedent(cand)), targets,
                                  min_passed=best.target_passed if best else 0)
                if vv.ok:
                    current, best, strategy = textwrap.dedent(cand), vv, "llm"
                    steps.append(str(data.get("summary") or "LLM-generated correction"))
                note(vv.ok, _explain(vv, targets))

        # 3) generate-and-validate mutation search (hill climbing, max 3 accepted edits)
        if targets and not done():
            focus = {fa.line for fa in failures if fa.line}
            excs = {fa.exception for fa in failures}
            sig = self.kb.signature(excs)
            scorer = self.kb.kind_score(sig)
            budget = max_candidates
            for _depth in range(3):
                improved = False
                for cand_src, desc, kind in mutation_candidates(current, fn, start - 1, focus, excs, budget, scorer):
                    budget -= 1
                    vv = self._verify(rel, build(cand_src), targets,
                                      min_passed=best.target_passed if best else 0)
                    self.kb.record_attempt(sig, kind, vv.ok)
                    if vv.ok:
                        current, best, improved = cand_src, vv, True
                        strategy = "rule+mutation-search" if steps and strategy == "rule" else (
                            "mutation-search" if strategy == "rule" else strategy)
                        steps.append(f"Mutation repair: {desc}")
                        break
                    if budget <= 0:
                        break
                if not improved or done() or budget <= 0:
                    break

        if current == src:
            return None
        desc = "; ".join(steps) if steps else "Candidate fix"
        v = best
        if targets and v and not v.complete:
            desc += (f" - partial: {v.target_passed}/{v.target_total} related failing tests now pass; "
                     "the rest need human/LLM review")
        after_text = build(current)
        old_block = "\n".join(file_text.splitlines()[start - 1:end])
        new_block = textwrap.indent(textwrap.dedent(current).strip("\n"), indent)
        return self._suggestion(rel, symbol, file_text, after_text, desc, strategy, findings, targets, v,
                                old_block, new_block, imports)

    def _module_level_fixes(self) -> list[FixSuggestion]:
        out = []
        by_file: dict[str, list[Finding]] = {}
        for f in self.findings:
            if f.rule_id == "SQA007":
                by_file.setdefault(f.file, []).append(f)
        for rel, fs in by_file.items():
            text = (self.scratch / rel).read_text()
            lines = text.splitlines()
            edits: list[Edit] = []
            tree = ast.parse(text)
            # match by variable name: earlier verified fixes may have shifted line numbers
            target_names = {m.group(1) for f in fs if (m := re.match(r"`(\w+)`", f.message))}
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)):
                    tgt = node.targets[0] if isinstance(node, ast.Assign) else node.target
                    name = tgt.id if isinstance(tgt, ast.Name) else getattr(tgt, "attr", "")
                    if name in target_names and isinstance(node.value, ast.Constant) and \
                            isinstance(node.value.value, str):
                        edits.append((*node_span(lines, node.value), f'os.environ.get("{name.upper()}", "")'))
            if not edits:
                continue
            replaced = apply_edits(text, edits)
            first = min(e[0] for e in edits)
            last = max(e[2] for e in edits)
            before_snip = "\n".join(lines[first - 1:last])
            after_snip = "\n".join(replaced.splitlines()[first - 1:last])
            after = ensure_import(replaced, "os")
            v = self._verify(rel, after, [])
            out.append(self._suggestion(rel, None, text, after, "Move hardcoded secret(s) to environment variables",
                                        "rule", fs, [], v, before_snip, after_snip, ["os"]))
        return out
