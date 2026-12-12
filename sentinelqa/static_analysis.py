"""AST-based static analysis rules (bugs, security weaknesses, incomplete code)."""
from __future__ import annotations

import ast
import re
from collections.abc import Iterator

from .models import Category, Finding, ModuleInfo, Severity

SECRET_NAME = re.compile(r"(pass(word|wd)?|secret|api[_-]?key|token|private[_-]?key|access[_-]?key|auth)", re.I)
SECRET_VALUE_SKIP = re.compile(r"^(|x+|\*+|changeme|<.*>|\$\{.*\}|your[_-].*|example.*|test|dummy|none|null)$", re.I)
SQL_KEYWORDS = re.compile(r"^\s*(select|insert|update|delete|drop|create|alter|replace)\b", re.I)
BUILTINS = {"list", "dict", "str", "int", "float", "set", "id", "type", "input", "sum", "max", "min",
            "len", "file", "filter", "map", "range", "object", "hash", "format", "bytes", "all", "any", "iter", "next"}


def _snippet(lines: list[str], lineno: int, ctx: int = 1) -> str:
    lo, hi = max(1, lineno - ctx), min(len(lines), lineno + ctx)
    return "\n".join(f"{i:>4} | {lines[i-1]}" for i in range(lo, hi + 1))


def _call_name(node: ast.Call) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        base = f.value
        prefix = _call_name(base) if isinstance(base, ast.Call) else (
            base.id if isinstance(base, ast.Name) else (ast.unparse(base) if isinstance(base, ast.Attribute) else "")
        )
        return f"{prefix}.{f.attr}" if prefix else f.attr
    return ""


def _is_dynamic_string(node: ast.AST) -> bool:
    if isinstance(node, ast.JoinedStr):
        return any(isinstance(v, ast.FormattedValue) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return True
    return False


def _string_text(node: ast.AST) -> str:
    """Best-effort literal text of a (possibly dynamic) string expression."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
    if isinstance(node, ast.BinOp):
        return _string_text(node.left)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return _string_text(node.func.value)
    return ""


def _is_incomplete_body(body: list[ast.stmt]) -> str | None:
    stmts = list(body)
    if stmts and isinstance(stmts[0], ast.Expr) and isinstance(stmts[0].value, ast.Constant) and isinstance(stmts[0].value.value, str):
        stmts = stmts[1:]  # strip docstring
    if not stmts:
        return "only a docstring"
    if len(stmts) == 1:
        s = stmts[0]
        if isinstance(s, ast.Pass):
            return "`pass`"
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis:
            return "`...`"
        if isinstance(s, ast.Raise) and s.exc is not None:
            exc = s.exc.func if isinstance(s.exc, ast.Call) else s.exc
            if isinstance(exc, ast.Name) and exc.id == "NotImplementedError":
                return "`raise NotImplementedError`"
    return None


class _Analyzer(ast.NodeVisitor):
    def __init__(self, mod: ModuleInfo, lines: list[str]):
        self.mod, self.lines = mod, lines
        self.findings: list[Finding] = []
        self.func_stack: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        self.class_stack: list[str] = []

    # ---------------------------------------------------------------- helpers
    @property
    def symbol(self) -> str | None:
        if not self.func_stack:
            return None
        f = self.func_stack[-1].name
        return f"{self.class_stack[-1]}.{f}" if self.class_stack else f

    def add(self, rule: str, title: str, msg: str, node: ast.AST, sev: Severity, cat: Category,
            rec: str | None = None, cwe: str | None = None, conf: float = 0.9) -> None:
        line = getattr(node, "lineno", 1)
        self.findings.append(Finding(
            rule_id=rule, title=title, message=msg, file=self.mod.path, line=line,
            end_line=getattr(node, "end_lineno", line), severity=sev, category=cat,
            symbol=self.symbol, snippet=_snippet(self.lines, line), recommendation=rec,
            cwe=cwe, confidence=conf,
        ))

    # ---------------------------------------------------------------- scopes
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.class_stack.append(node.name)
        self.generic_visit(node)
        self.class_stack.pop()

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.func_stack.append(node)
        is_abstract = any(
            (isinstance(d, ast.Name) and d.id in {"abstractmethod", "overload"}) or
            (isinstance(d, ast.Attribute) and d.attr in {"abstractmethod", "overload"})
            for d in node.decorator_list
        )
        in_protocol = False
        reason = _is_incomplete_body(node.body)
        if reason and not is_abstract and not in_protocol and not self.mod.is_test:
            self.add("SQA010", "Incomplete function",
                     f"`{self.symbol}` has no implementation (body is {reason}).", node,
                     Severity.HIGH if "NotImplemented" in reason else Severity.MEDIUM, Category.INCOMPLETE,
                     "Implement the function or mark it abstract; callers will get wrong results or crash.")
        # mutable defaults
        for d in node.args.defaults + [x for x in node.args.kw_defaults if x is not None]:
            if isinstance(d, (ast.List, ast.Dict, ast.Set)) or (
                isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id in {"list", "dict", "set"}
            ):
                self.add("SQA003", "Mutable default argument",
                         f"`{node.name}` uses a mutable default ({ast.unparse(d)}); it is shared across calls.",
                         d, Severity.HIGH, Category.BUG,
                         "Use `None` as the default and create the object inside the function.", conf=0.95)
        for a in node.args.args + node.args.kwonlyargs:
            if a.arg in BUILTINS:
                self.add("SQA016", "Argument shadows builtin", f"Parameter `{a.arg}` shadows a Python builtin.",
                         a, Severity.LOW, Category.STYLE, "Rename the parameter.", conf=0.7)
        self._check_returns(node)
        self._check_unused_locals(node)
        self._check_unreachable(node.body)
        self.generic_visit(node)
        self.func_stack.pop()

    visit_FunctionDef = _visit_func
    visit_AsyncFunctionDef = _visit_func

    # ---------------------------------------------------------------- function-level checks
    def _check_returns(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        value_returns, bare_returns = [], []
        for sub in self._walk_no_nested(node):
            if isinstance(sub, ast.Return):
                (value_returns if sub.value is not None and not (
                    isinstance(sub.value, ast.Constant) and sub.value.value is None) else bare_returns).append(sub)
        if not value_returns:
            return
        falls_off = not self._always_terminates(node.body)
        if bare_returns or falls_off:
            self.add("SQA015", "Inconsistent return paths",
                     f"`{self.symbol}` returns a value on some paths but implicitly returns None on others.",
                     node, Severity.MEDIUM, Category.BUG,
                     "Make every path return an explicit value (or raise).", conf=0.75)

    def _always_terminates(self, body: list[ast.stmt]) -> bool:
        if not body:
            return False
        last = body[-1]
        if isinstance(last, (ast.Return, ast.Raise)):
            return True
        if isinstance(last, ast.If):
            return self._always_terminates(last.body) and self._always_terminates(last.orelse)
        if isinstance(last, ast.Try):
            return (self._always_terminates(last.body) or self._always_terminates(last.orelse)) and all(
                self._always_terminates(h.body) for h in last.handlers)
        if isinstance(last, (ast.With, ast.AsyncWith)):
            return self._always_terminates(last.body)
        if isinstance(last, ast.While) and isinstance(last.test, ast.Constant) and last.test.value is True:
            return True
        if isinstance(last, ast.Match):
            return all(self._always_terminates(c.body) for c in last.cases)
        if isinstance(last, ast.Expr) and isinstance(last.value, ast.Call):
            n = _call_name(last.value)
            return n in {"sys.exit", "exit", "os._exit"}
        return False

    @staticmethod
    def _walk_no_nested(node: ast.AST) -> Iterator[ast.AST]:
        todo = list(ast.iter_child_nodes(node))
        while todo:
            n = todo.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            yield n
            todo.extend(ast.iter_child_nodes(n))

    def _check_unused_locals(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        stored: dict[str, ast.AST] = {}
        loaded: set[str] = set()
        declared_outer: set[str] = set()
        for sub in self._walk_no_nested(node):
            if isinstance(sub, (ast.Global, ast.Nonlocal)):
                declared_outer.update(sub.names)
            elif isinstance(sub, ast.Name):
                if isinstance(sub.ctx, ast.Store):
                    stored.setdefault(sub.id, sub)
                else:
                    loaded.add(sub.id)
        # names used inside nested functions/lambdas count as loaded
        for sub in ast.walk(node):
            if sub is not node and isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                loaded.update(n.id for n in ast.walk(sub) if isinstance(n, ast.Name))
        loop_targets: set[str] = set()
        for sub in self._walk_no_nested(node):
            tgt = sub.target if isinstance(sub, (ast.For, ast.AsyncFor, ast.comprehension)) else None
            if tgt is not None:
                loop_targets.update(n.id for n in ast.walk(tgt) if isinstance(n, ast.Name))
            if isinstance(sub, ast.Assign) and any(isinstance(t, (ast.Tuple, ast.List)) for t in sub.targets):
                for t in sub.targets:
                    loop_targets.update(n.id for n in ast.walk(t) if isinstance(n, ast.Name))
        for name, n in stored.items():
            if name.startswith("_") or name in loaded or name in declared_outer or name in loop_targets:
                continue
            self.add("SQA028", "Unused local variable",
                     f"`{name}` is assigned in `{self.symbol}` but never used — possibly the wrong variable is returned.",
                     n, Severity.LOW, Category.BUG, "Remove the assignment or use the value.", conf=0.6)

    def _check_unreachable(self, body: list[ast.stmt]) -> None:
        for i, stmt in enumerate(body):
            if isinstance(stmt, (ast.Return, ast.Raise, ast.Continue, ast.Break)) and i + 1 < len(body):
                self.add("SQA012", "Unreachable code",
                         f"Code after `{type(stmt).__name__.lower()}` can never execute.", body[i + 1],
                         Severity.MEDIUM, Category.BUG, "Remove dead code or fix the control flow.")
                break
            for field in ("body", "orelse", "finalbody"):
                sub = getattr(stmt, field, None)
                if isinstance(sub, list) and not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    self._check_unreachable(sub)
            if isinstance(stmt, ast.Try):
                for h in stmt.handlers:
                    self._check_unreachable(h.body)

    # ---------------------------------------------------------------- statement checks
    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        swallowed = all(isinstance(s, (ast.Pass, ast.Continue)) or (
            isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)) for s in node.body)
        if node.type is None:
            self.add("SQA001", "Bare except",
                     "Bare `except:` also catches KeyboardInterrupt/SystemExit and hides real errors.",
                     node, Severity.MEDIUM, Category.BUG, "Catch specific exception types.", cwe="CWE-396")
        elif swallowed and isinstance(node.type, ast.Name) and node.type.id in {"Exception", "BaseException"}:
            self.add("SQA002", "Exception swallowed",
                     "A broad exception is caught and silently ignored.", node, Severity.MEDIUM, Category.BUG,
                     "Log the error or handle it explicitly.", cwe="CWE-390")
        self.generic_visit(node)

    def visit_Try(self, node: ast.Try) -> None:
        for s in node.finalbody:
            for sub in ast.walk(s):
                if isinstance(sub, ast.Return):
                    self.add("SQA025", "Return in finally",
                             "`return` inside `finally` silently discards in-flight exceptions.",
                             sub, Severity.MEDIUM, Category.BUG, "Move the return out of the finally block.")
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        # range(len(x) + 1) -> off-by-one
        it = node.iter
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "range" and it.args:
            last = it.args[-1] if len(it.args) <= 2 else it.args[1]
            if (isinstance(last, ast.BinOp) and isinstance(last.op, ast.Add) and
                    isinstance(last.left, ast.Call) and isinstance(last.left.func, ast.Name) and
                    last.left.func.id == "len" and isinstance(last.right, ast.Constant) and last.right.value == 1):
                self.add("SQA013", "Probable off-by-one",
                         f"`{ast.unparse(it)}` iterates one past the last valid index.", it,
                         Severity.HIGH, Category.BUG, "Use `range(len(seq))` or iterate the sequence directly.",
                         cwe="CWE-193", conf=0.85)
        # mutating the list being iterated
        if isinstance(node.iter, ast.Name):
            target = node.iter.id
            for sub in ast.walk(ast.Module(body=node.body, type_ignores=[])):
                if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and
                        isinstance(sub.func.value, ast.Name) and sub.func.value.id == target and
                        sub.func.attr in {"remove", "append", "insert", "pop", "clear", "extend"}):
                    self.add("SQA024", "Collection modified during iteration",
                             f"`{target}.{sub.func.attr}()` is called while iterating over `{target}`; items get skipped.",
                             sub, Severity.HIGH, Category.BUG,
                             "Iterate over a copy (`list(x)`) or build a new collection.", conf=0.9)
                    break
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        s = node.slice
        if (isinstance(s, ast.Call) and isinstance(s.func, ast.Name) and s.func.id == "len" and s.args and
                isinstance(node.value, ast.Name) and isinstance(s.args[0], ast.Name) and s.args[0].id == node.value.id
                and isinstance(node.ctx, ast.Load)):
            self.add("SQA013", "Probable off-by-one",
                     f"`{ast.unparse(node)}` is always out of range.", node, Severity.HIGH, Category.BUG,
                     "The last element is at index `len(x) - 1` (or use `x[-1]`).", cwe="CWE-193")
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(comp, ast.Constant) and comp.value is None:
                self.add("SQA009", "Comparison to None with ==",
                         "Use `is None` / `is not None`; `==` can be overridden.", node, Severity.LOW, Category.STYLE,
                         "Replace with an identity check.", conf=0.95)
            if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(comp, ast.Constant) and \
                    isinstance(comp.value, (int, str, float, bytes)) and not isinstance(comp.value, bool):
                self.add("SQA014", "Identity comparison with literal",
                         f"`{ast.unparse(node)}` compares identity, not value; result depends on interning.",
                         node, Severity.MEDIUM, Category.BUG, "Use `==` / `!=`.")
        if len(node.ops) == 1 and ast.dump(node.left) == ast.dump(node.comparators[0]) and \
                isinstance(node.ops[0], (ast.Eq, ast.NotEq, ast.Lt, ast.Gt, ast.LtE, ast.GtE)):
            self.add("SQA020", "Self comparison", f"`{ast.unparse(node)}` compares an expression with itself.",
                     node, Severity.MEDIUM, Category.BUG, "Compare against the intended value.")
        self.generic_visit(node)

    def visit_Assert(self, node: ast.Assert) -> None:
        if not self.mod.is_test and self.func_stack:
            self.add("SQA011", "Assert used for runtime validation",
                     "Asserts are stripped with `python -O`; validation silently disappears.", node,
                     Severity.LOW, Category.BUG, "Raise ValueError/TypeError instead.", conf=0.7)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self._check_secret(node.targets, node.value, node)
        for t in node.targets:
            if isinstance(t, ast.Name) and isinstance(node.value, ast.Name) and t.id == node.value.id:
                self.add("SQA020", "Self assignment", f"`{t.id} = {t.id}` has no effect.", node,
                         Severity.MEDIUM, Category.BUG, "Assign the intended value.")
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self._check_secret([node.target], node.value, node)
        self.generic_visit(node)

    def _check_secret(self, targets: list[ast.expr], value: ast.expr, node: ast.AST) -> None:
        if self.mod.is_test:
            return
        if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
            return
        v = value.value
        if len(v) < 6 or SECRET_VALUE_SKIP.match(v) or " " in v:
            return
        for t in targets:
            name = t.id if isinstance(t, ast.Name) else (t.attr if isinstance(t, ast.Attribute) else "")
            if name and SECRET_NAME.search(name) and not name.lower().endswith(("_url", "_path", "_name", "_field", "_header")):
                self.add("SQA007", "Hardcoded secret",
                         f"`{name}` appears to contain a hardcoded credential.", node, Severity.HIGH,
                         Category.SECURITY, "Load secrets from environment variables or a secret manager.",
                         cwe="CWE-798", conf=0.8)

    def visit_Call(self, node: ast.Call) -> None:
        name = _call_name(node)
        short = name.rsplit(".", 1)[-1]
        kw = {k.arg: k.value for k in node.keywords if k.arg}

        if name in {"eval", "exec"}:
            self.add("SQA004", f"Use of {name}()",
                     f"`{name}()` executes arbitrary code; with untrusted input this is code injection.",
                     node, Severity.HIGH, Category.SECURITY,
                     "Use `ast.literal_eval`, a parser, or an explicit dispatch table.", cwe="CWE-95")
        if name in {"os.system", "os.popen"} or (
            name.startswith("subprocess.") and isinstance(kw.get("shell"), ast.Constant) and kw["shell"].value is True
        ):
            dyn = bool(node.args) and _is_dynamic_string(node.args[0])
            self.add("SQA005", "Shell command execution",
                     f"`{name}` runs through a shell{' with a dynamically built command' if dyn else ''}.", node,
                     Severity.CRITICAL if dyn else Severity.HIGH, Category.SECURITY,
                     "Pass an argument list to subprocess without shell=True.", cwe="CWE-78")
        if short in {"execute", "executemany", "executescript", "raw", "text"} and node.args:
            q = node.args[0]
            qtext = _string_text(q)
            if _is_dynamic_string(q) and (SQL_KEYWORDS.search(qtext) or short in {"execute", "executemany"}):
                self.add("SQA006", "SQL injection",
                         "SQL query is built with string formatting/concatenation.", node, Severity.CRITICAL,
                         Category.SECURITY, "Use parameterised queries (`cursor.execute(sql, params)`).",
                         cwe="CWE-89", conf=0.9)
        if name in {"pickle.load", "pickle.loads", "marshal.loads", "shelve.open"} or (
            name in {"yaml.load"} and "Loader" not in kw
        ):
            self.add("SQA008", "Unsafe deserialization",
                     f"`{name}` can execute code when fed untrusted data.", node, Severity.HIGH, Category.SECURITY,
                     "Use JSON or `yaml.safe_load`.", cwe="CWE-502")
        if name in {"hashlib.md5", "hashlib.sha1", "md5", "sha1"}:
            self.add("SQA017", "Weak hash algorithm",
                     f"`{name}` is not suitable for passwords or integrity against attackers.", node,
                     Severity.MEDIUM, Category.SECURITY, "Use hashlib.sha256 / bcrypt / argon2 for passwords.",
                     cwe="CWE-327", conf=0.7)
        if name.startswith("random.") and self.func_stack and re.search(
                r"token|password|secret|otp|key|salt|nonce", self.func_stack[-1].name, re.I):
            self.add("SQA018", "Insecure randomness",
                     "`random` is predictable; do not use it for security tokens.", node, Severity.MEDIUM,
                     Category.SECURITY, "Use the `secrets` module.", cwe="CWE-330")
        if isinstance(kw.get("verify"), ast.Constant) and kw["verify"].value is False:
            self.add("SQA019", "TLS verification disabled", "`verify=False` disables certificate checks.", node,
                     Severity.HIGH, Category.SECURITY, "Keep TLS verification enabled.", cwe="CWE-295")
        self.generic_visit(node)


def analyze_module(mod: ModuleInfo, tree: ast.Module | None, source: str) -> list[Finding]:
    lines = source.splitlines()
    if tree is None:
        return [Finding("SQA026", "Syntax error", f"File cannot be parsed: {mod.parse_error}", mod.path, 1,
                        Severity.CRITICAL, Category.BUG, recommendation="Fix the syntax error.")]
    a = _Analyzer(mod, lines)
    a.visit(tree)
    findings = a.findings
    for i, line in enumerate(lines, 1):
        m = re.search(r"#\s*(TODO|FIXME|XXX|HACK)\b[:\s]*(.*)", line)
        if m:
            findings.append(Finding("SQA022", f"{m.group(1)} marker", m.group(2).strip() or m.group(1),
                                    mod.path, i, Severity.INFO, Category.INCOMPLETE,
                                    snippet=_snippet(lines, i, 0), confidence=1.0))
    return findings
