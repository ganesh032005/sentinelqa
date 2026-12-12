"""Maintainability metrics and code-duplication detection."""
from __future__ import annotations

import ast
import hashlib
import io
import math
import re
import tokenize
from collections import defaultdict
from pathlib import Path
from typing import Any

from .models import Category, Finding, FunctionInfo, ModuleInfo, Severity

COMPLEXITY_WARN, COMPLEXITY_HIGH = 10, 20
LENGTH_WARN = 60
PARAMS_WARN = 6
NESTING_WARN = 4


# --------------------------------------------------------------------------- maintainability
def halstead_volume(source: str) -> float:
    operators, operands = [], []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.OP or (tok.type == tokenize.NAME and tok.string in {
                    "and", "or", "not", "in", "is", "if", "else", "for", "while", "return", "def", "lambda"}):
                operators.append(tok.string)
            elif tok.type in (tokenize.NAME, tokenize.NUMBER, tokenize.STRING):
                operands.append(tok.string)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return 0.0
    n = len(set(operators)) + len(set(operands))
    N = len(operators) + len(operands)
    return N * math.log2(n) if n > 1 else 0.0


def maintainability_index(source: str, complexity: int, sloc: int) -> float:
    """Microsoft-normalised MI in [0, 100]."""
    if sloc <= 0:
        return 100.0
    vol = max(halstead_volume(source), 1.0)
    mi = 171 - 5.2 * math.log(vol) - 0.23 * complexity - 16.2 * math.log(sloc)
    return round(max(0.0, min(100.0, mi * 100 / 171)), 1)


def function_findings(fn: FunctionInfo) -> list[Finding]:
    out: list[Finding] = []

    def add(rule: str, title: str, msg: str, sev: Severity, rec: str) -> None:
        out.append(Finding(rule, title, msg, fn.file, fn.lineno, sev, Category.MAINTAINABILITY,
                           symbol=fn.qualname, recommendation=rec, end_line=fn.end_lineno, confidence=1.0))

    if fn.complexity > COMPLEXITY_WARN:
        add("SQM001", "High cyclomatic complexity",
            f"`{fn.qualname}` has complexity {fn.complexity} (threshold {COMPLEXITY_WARN}).",
            Severity.HIGH if fn.complexity > COMPLEXITY_HIGH else Severity.MEDIUM,
            "Split into smaller functions; replace conditionals with lookup tables or polymorphism.")
    if fn.loc > LENGTH_WARN:
        add("SQM002", "Long function", f"`{fn.qualname}` is {fn.loc} lines long.", Severity.LOW,
            "Extract cohesive blocks into helper functions.")
    nparams = len([a for a in fn.args if a not in {"self", "cls"}])
    if nparams > PARAMS_WARN:
        add("SQM003", "Too many parameters", f"`{fn.qualname}` takes {nparams} parameters.", Severity.LOW,
            "Group related parameters into a dataclass.")
    if fn.max_nesting > NESTING_WARN:
        add("SQM004", "Deep nesting", f"`{fn.qualname}` nests {fn.max_nesting} levels deep.", Severity.MEDIUM,
            "Use guard clauses / early returns to flatten the logic.")
    if fn.is_public and not fn.docstring and fn.loc > 15 and not fn.file.split("/")[-1].startswith("test_"):
        add("SQM005", "Missing docstring", f"Public function `{fn.qualname}` has no docstring.", Severity.INFO,
            "Document purpose, parameters and return value.")
    return out


def module_metrics(modules: list[ModuleInfo], root: Path) -> dict[str, Any]:
    per_module = []
    for m in modules:
        if m.parse_error:
            continue
        src = (root / m.path).read_text(errors="replace")
        sloc = sum(1 for l in src.splitlines() if l.strip() and not l.strip().startswith("#"))
        cc = sum(f.complexity for f in m.functions) or 1
        per_module.append({
            "path": m.path, "sloc": sloc, "functions": len(m.functions), "classes": len(m.classes),
            "complexity": cc, "avg_complexity": round(cc / max(len(m.functions), 1), 2),
            "maintainability_index": maintainability_index(src, cc, sloc), "is_test": m.is_test,
        })
    # Project MI = LOC-weighted mean of per-function MI (the Visual Studio convention), so file size
    # alone does not drag the score down.
    fn_mi = [(maintainability_index(f.source, f.complexity, f.loc), f.loc)
             for m in modules if not m.is_test and not m.parse_error for f in m.functions]
    if fn_mi:
        avg_mi = sum(mi * loc for mi, loc in fn_mi) / max(sum(loc for _, loc in fn_mi), 1)
    else:
        src_mods = [p for p in per_module if not p["is_test"]] or per_module
        avg_mi = sum(p["maintainability_index"] * p["sloc"] for p in src_mods) / max(sum(p["sloc"] for p in src_mods), 1)
    return {"modules": per_module, "avg_maintainability_index": round(avg_mi, 1),
            "total_sloc": sum(p["sloc"] for p in per_module)}


# --------------------------------------------------------------------------- duplication
class _Normalizer(ast.NodeTransformer):
    """Rename identifiers / constants so structurally identical code hashes equal (Type-2 clones)."""

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.copy_location(ast.Name(id="_v", ctx=node.ctx), node)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        return ast.copy_location(ast.arg(arg="_a", annotation=None), node)

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        return ast.copy_location(ast.Constant(value=type(node.value).__name__), node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self.generic_visit(node)
        node.name = "_f"
        node.decorator_list = []
        node.returns = None
        if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            node.body = node.body[1:] or [ast.Pass()]
        return node

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]


def _stmt_count(node: ast.AST) -> int:
    return sum(1 for n in ast.walk(node) if isinstance(n, ast.stmt))


_TOKEN_NORM = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
_KEYWORDS = {"if", "else", "elif", "for", "while", "return", "def", "class", "try", "except", "finally", "with",
             "as", "in", "not", "and", "or", "is", "None", "True", "False", "import", "from", "raise", "yield",
             "lambda", "pass", "break", "continue", "assert", "del", "global", "nonlocal", "await", "async"}


def _norm_line(line: str) -> str:
    s = line.strip()
    if not s or s.startswith("#") or s.startswith(("import ", "from ", '"""', "'''", "@")):
        return ""
    return _TOKEN_NORM.sub(lambda m: m.group(0) if m.group(0) in _KEYWORDS else "N", s)


def detect_duplication(modules: list[ModuleInfo], trees: dict[str, ast.Module], root: Path,
                       window: int = 6) -> tuple[list[Finding], dict[str, Any]]:
    findings: list[Finding] = []
    # 1) function-level structural clones
    buckets: dict[str, list[tuple[str, ast.AST, str]]] = defaultdict(list)
    for m in modules:
        tree = trees.get(m.path)
        if tree is None or m.is_test:
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _stmt_count(node) >= 4:
                norm = _Normalizer().visit(ast.parse(ast.unparse(node)).body[0])
                h = hashlib.sha1(ast.dump(norm).encode()).hexdigest()
                buckets[h].append((m.path, node, node.name))
    clone_groups = []
    dup_lines: dict[str, set[int]] = defaultdict(set)
    for group in buckets.values():
        if len(group) < 2:
            continue
        members = [{"file": f, "symbol": n, "line": node.lineno, "end_line": node.end_lineno} for f, node, n in group]
        clone_groups.append({"kind": "function", "members": members})
        first = members[0]
        for mem in members[1:]:
            findings.append(Finding(
                "SQD001", "Duplicated function",
                f"`{mem['symbol']}` is structurally identical to `{first['symbol']}` "
                f"({first['file']}:{first['line']}).", mem["file"], mem["line"], Severity.MEDIUM,
                Category.DUPLICATION, symbol=mem["symbol"], end_line=mem["end_line"],
                recommendation="Extract the shared logic into one function and reuse it.", confidence=0.95))
        for mem in members:
            dup_lines[mem["file"]].update(range(mem["line"], (mem["end_line"] or mem["line"]) + 1))

    # 2) line-window clones (copy-pasted blocks inside larger functions)
    seen: dict[str, tuple[str, int]] = {}
    reported: set[tuple[str, str]] = set()
    total_lines = 0
    for m in modules:
        if m.is_test or m.parse_error:
            continue
        raw = (root / m.path).read_text(errors="replace").splitlines()
        norm = [(i + 1, _norm_line(l)) for i, l in enumerate(raw)]
        norm = [(i, l) for i, l in norm if l]
        total_lines += len(norm)
        for k in range(len(norm) - window + 1):
            chunk = norm[k:k + window]
            key = hashlib.sha1("\n".join(l for _, l in chunk).encode()).hexdigest()
            start = chunk[0][0]
            if key in seen:
                of, ol = seen[key]
                if of == m.path and abs(ol - start) < window:
                    continue
                pair = (f"{of}:{ol // 20}", f"{m.path}:{start // 20}")
                already = any(start in dup_lines[m.path] for _ in [0])
                dup_lines[m.path].update(i for i, _ in chunk)
                dup_lines[of].update(range(ol, ol + window))
                if pair not in reported and not already:
                    reported.add(pair)
                    findings.append(Finding(
                        "SQD002", "Duplicated code block",
                        f"{window}+ lines starting here duplicate {of}:{ol}.", m.path, start, Severity.LOW,
                        Category.DUPLICATION, end_line=chunk[-1][0],
                        recommendation="Factor the repeated block into a helper.", confidence=0.8))
                    clone_groups.append({"kind": "block", "members": [
                        {"file": of, "line": ol}, {"file": m.path, "line": start}]})
            else:
                seen[key] = (m.path, start)
    dup_count = sum(len(v) for v in dup_lines.values())
    stats = {
        "clone_groups": clone_groups,
        "duplicated_lines": dup_count,
        "duplication_pct": round(100 * dup_count / total_lines, 1) if total_lines else 0.0,
    }
    return findings, stats
