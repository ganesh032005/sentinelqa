"""Automated unit-test generation.

Three complementary engines:
  1. Doctest/specification mining - turns `>>>` examples in docstrings into pytest assertions.
  2. Property & robustness tests  - type-directed boundary inputs, determinism (catches shared state
     such as mutable defaults) and "no unexpected crash" contracts.
  3. LLM test writer              - intent-based tests from names/docstrings (when a provider is set).
Generated tests are written to a separate folder in the shadow workspace, never into the original code.
"""
from __future__ import annotations

import ast
import doctest
import logging
import re
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from .llm import LLMProvider
from .llm.prompts import TESTGEN_SYSTEM, TESTGEN_USER
from .models import FunctionInfo, ModuleInfo

log = logging.getLogger("sentinelqa.testgen")
GEN_DIR = "sentinel_generated_tests"

SIDE_EFFECT_PATTERNS = re.compile(
    r"\b(open|input|print)\(|requests\.|urllib|socket|subprocess|os\.(remove|unlink|system|rmdir|makedirs)|"
    r"shutil\.|sqlite3\.connect|time\.sleep|random\.|datetime\.now|threading|asyncio|smtplib|exit\(")

TYPICAL = {
    "int": ["3", "10"], "float": ["2.5", "10.0"], "str": ["'abc'", "'Hello World'"], "bool": ["True"],
    "list[int]": ["[3, 1, 2]"], "list[float]": ["[1.5, 2.5, 4.0]"], "list[str]": ["['b', 'a']"],
    "list": ["[3, 1, 2]"], "dict": ["{'a': 1, 'b': 2}"], "dict[str, int]": ["{'a': 1, 'b': 2}"],
    "dict[str, float]": ["{'a': 1.5, 'b': 2.0}"], "tuple[int, int]": ["(1, 2)"],
}
EDGE = {
    "int": ["0", "-1"], "float": ["0.0", "-1.5"], "str": ["''"], "bool": ["False"],
    "list[int]": ["[]", "[5]"], "list[float]": ["[]", "[0.0]"], "list[str]": ["[]"], "list": ["[]"],
    "dict": ["{}"], "dict[str, int]": ["{}"], "dict[str, float]": ["{}"], "tuple[int, int]": ["(0, 0)"],
}
HELPERS = '''
VALIDATION_ERRORS = (ValueError, TypeError, SyntaxError)


def _outcome(fn, *args, **kwargs):
    """Call fn and normalise the result so explicit validation errors compare equal."""
    try:
        return ("ok", fn(*args, **kwargs))
    except VALIDATION_ERRORS as e:
        return ("rejected", type(e).__name__)
'''
CRASH_EXCEPTIONS = "(ZeroDivisionError, IndexError, KeyError, AttributeError, UnboundLocalError, RecursionError, NameError)"


@dataclass
class GeneratedSuite:
    files: dict[str, str] = field(default_factory=dict)       # relative path -> code
    tests_by_symbol: dict[str, list[str]] = field(default_factory=dict)
    engines: dict[str, int] = field(default_factory=lambda: {"doctest": 0, "property": 0, "llm": 0})

    @property
    def count(self) -> int:
        return sum(self.engines.values())


def import_module_name(module: str) -> str:
    return module[4:] if module.startswith("src.") else module


def _norm_type(t: str) -> str:
    t = t.replace("List", "list").replace("Dict", "dict").replace("Tuple", "tuple").replace("typing.", "")
    t = re.sub(r"\s+", "", t)
    t = t.replace(",", ", ")
    for alias in ("Sequence", "Iterable"):
        t = t.replace(f"{alias}[", "list[")
    return t


def _safe_ident(s: str) -> str:
    return re.sub(r"\W", "_", s)


# --------------------------------------------------------------------------- 1. doctest mining
def _doctest_tests(fn: FunctionInfo, mod_import: str) -> list[tuple[str, str]]:
    if not fn.docstring or ">>>" not in fn.docstring:
        return []
    try:
        examples = doctest.DocTestParser().get_examples(fn.docstring)
    except ValueError:
        return []
    body: list[str] = []
    for ex in examples:
        src = ex.source.strip()
        want = ex.want.strip()
        if ex.exc_msg is not None or want.startswith("Traceback"):
            m = re.search(r"^(\w+(?:\.\w+)*)(?::|$)", (ex.exc_msg or want.splitlines()[-1]).strip(), re.M)
            exc = m.group(1).split(".")[-1] if m else "Exception"
            body.append(f"with pytest.raises({exc}):\n    {src}")
        elif want:
            try:
                ast.literal_eval(want)
                body.append(f"assert ({src}) == {want}, {repr(src + ' should equal ' + want)}")
            except (ValueError, SyntaxError):
                body.append(f"assert repr({src}) == {want!r}")
        else:
            body.append(src)
    if not any(b.startswith(("assert", "with pytest.raises")) for b in body):
        return []
    name = f"test_spec_{_safe_ident(fn.qualname)}"
    code = f"def {name}():\n" + textwrap.indent("\n".join(body), "    ") + "\n"
    return [(name, code)]


# --------------------------------------------------------------------------- 2. property tests
def _is_pure_candidate(fn: FunctionInfo) -> bool:
    return (fn.is_public and not fn.is_method and not SIDE_EFFECT_PATTERNS.search(fn.source)
            and "yield" not in fn.source and not fn.name.startswith("test"))


def _arg_types(fn: FunctionInfo) -> dict[str, str] | None:
    required = [a for a in fn.args if a not in fn.defaults and a not in {"self", "cls"}]
    types: dict[str, str] = {}
    for a in required:
        t = fn.annotations.get(a)
        if not t:
            return None
        nt = _norm_type(t)
        if nt not in TYPICAL:
            return None
        types[a] = nt
    return types if types else None


def _property_tests(fn: FunctionInfo) -> list[tuple[str, str]]:
    if not _is_pure_candidate(fn):
        return []
    types = _arg_types(fn)
    if types is None:
        return []
    tests: list[tuple[str, str]] = []
    ident = _safe_ident(fn.qualname)
    call_typ = ", ".join(f"{a}={TYPICAL[t][0]}" for a, t in types.items())
    # determinism: same input twice -> same output (detects hidden shared/mutable state)
    tests.append((f"test_prop_{ident}_deterministic", textwrap.dedent(f"""
        def test_prop_{ident}_deterministic():
            first = _outcome({fn.name}, {call_typ})
            second = _outcome({fn.name}, {call_typ})
            assert first == second, "{fn.name} returned different results for identical input (hidden shared state?)"
        """).lstrip()))
    # inputs must not be mutated
    mutables = [a for a, t in types.items() if t.startswith(("list", "dict"))]
    if mutables:
        setup = "\n    ".join(f"{a} = {TYPICAL[types[a]][0]}" for a in types)
        snap = "\n    ".join(f"{a}_before = copy.deepcopy({a})" for a in mutables)
        check = "\n    ".join(f"assert {a} == {a}_before, '{fn.name} mutated its `{a}` argument'" for a in mutables)
        args = ", ".join(f"{a}={a}" for a in types)
        tests.append((f"test_prop_{ident}_no_input_mutation",
                      f"def test_prop_{ident}_no_input_mutation():\n    {setup}\n    {snap}\n    _outcome({fn.name}, {args})\n    {check}\n"))
    # robustness on boundary values: validation errors are fine, crashes are not
    for i, a in enumerate(types):
        for j, edge in enumerate(EDGE[types[a]]):
            args = ", ".join(f"{b}={edge if b == a else TYPICAL[t][0]}" for b, t in types.items())
            name = f"test_prop_{ident}_edge_{_safe_ident(a)}_{j}"
            label = f"{fn.name}({args})".replace("{", "{{").replace("}", "}}").replace('"', "'")
            tests.append((name, textwrap.dedent(f"""
                def {name}():
                    try:
                        {fn.name}({args})
                    except {CRASH_EXCEPTIONS} as e:
                        pytest.fail(f"{label} crashed with {{type(e).__name__}}: {{e}}")
                    except VALIDATION_ERRORS:
                        pass  # explicit input validation is acceptable behaviour
                """).lstrip()))
        if i >= 3:
            break
    return tests


# --------------------------------------------------------------------------- 3. LLM tests
def _llm_tests(provider: LLMProvider, fn: FunctionInfo, mod_import: str) -> str | None:
    import_name = fn.class_name or fn.name
    data = provider.complete_json(TESTGEN_SYSTEM, TESTGEN_USER.format(
        module=mod_import, symbol=fn.qualname, import_name=import_name, source=fn.source[:6000]), max_tokens=2500,
        purpose="tests", target=f"{fn.file}::{fn.qualname}")
    if data is None:
        return None  # no usable reply; already counted in provider.stats

    code = data.get("code") if isinstance(data, dict) else None

    def reject(reason: str) -> None:
        provider.stats.add_suggestion("tests", f"{fn.file}::{fn.qualname}", False, reason, str(code or data))

    if not isinstance(code, str) or not code:
        return reject("reply had no `code` field")
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return reject(f"not valid Python: {e}")
    forbidden = re.compile(r"\b(subprocess|socket|requests|urllib|os\.system|shutil\.rmtree|eval\(|exec\()")
    if bad := forbidden.search(code):
        return reject(f"uses a forbidden API: {bad.group(1)}")
    if not any(isinstance(n, ast.FunctionDef) and n.name.startswith("test") for n in tree.body):
        return reject("contains no test function")
    provider.stats.add_suggestion("tests", f"{fn.file}::{fn.qualname}", True, "added to the test suite", code)
    return code


def generate_tests(modules: list[ModuleInfo], provider: LLMProvider | None = None,
                   max_llm_functions: int = 25) -> GeneratedSuite:
    suite = GeneratedSuite()
    llm_budget = max_llm_functions if provider and provider.available else 0
    for m in modules:
        if m.is_test or m.parse_error or not m.functions or Path(m.path).name == "__main__.py":
            continue
        mod_import = import_module_name(m.module)
        if not mod_import or mod_import.split(".")[-1] in {"setup", "conftest"}:
            continue
        chunks: list[str] = []
        for fn in m.functions:
            if fn.name.startswith("__"):
                continue
            for name, code in _doctest_tests(fn, mod_import):
                chunks.append(code)
                suite.engines["doctest"] += 1
                suite.tests_by_symbol.setdefault(f"{m.path}::{fn.qualname}", []).append(name)
            for name, code in _property_tests(fn):
                chunks.append(code)
                suite.engines["property"] += 1
                suite.tests_by_symbol.setdefault(f"{m.path}::{fn.qualname}", []).append(name)
            if llm_budget > 0 and fn.is_public and fn.loc >= 3 and not fn.is_method:
                code = _llm_tests(provider, fn, mod_import)  # type: ignore[arg-type]
                llm_budget -= 1
                if code:
                    fname = f"{GEN_DIR}/test_llm_{_safe_ident(mod_import)}_{_safe_ident(fn.qualname)}.py"
                    suite.files[fname] = code
                    n = len(re.findall(r"^def test", code, re.M))
                    suite.engines["llm"] += n
                    suite.tests_by_symbol.setdefault(f"{m.path}::{fn.qualname}", []).extend(
                        re.findall(r"^def (test\w+)", code, re.M))
        if chunks:
            header = (f'"""Auto-generated by SentinelQA for `{mod_import}`. Do not edit."""\n'
                      f"import copy  # noqa: F401\nimport pytest  # noqa: F401\nfrom {mod_import} import *  # noqa: F401,F403\n"
                      f"{HELPERS}\n")
            names = sorted({fn.name for fn in m.functions if not fn.is_method and not fn.name.startswith("__")})
            if names:
                header += f"from {mod_import} import {', '.join(names)}  # noqa: F401\n"
            classes = sorted(set(m.classes))
            if classes:
                header += f"from {mod_import} import {', '.join(classes)}  # noqa: F401\n"
            suite.files[f"{GEN_DIR}/test_gen_{_safe_ident(mod_import)}.py"] = header + "\n\n" + "\n\n".join(chunks)
    if suite.files:
        suite.files[f"{GEN_DIR}/__init__.py"] = ""
    return suite


def write_suite(suite: GeneratedSuite, workspace: Path) -> list[str]:
    written = []
    for rel, code in suite.files.items():
        p = workspace / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(code)
        written.append(rel)
    return written
