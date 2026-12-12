
from sentinelqa.models import FunctionInfo
from sentinelqa.parser import parse_project
from sentinelqa.repair import compose_fixes, fix_mutable_default, fix_off_by_one, fix_sql_injection, mutation_candidates
from sentinelqa.testgen import generate_tests


def test_generated_tests_compile(demo_root):
    suite = generate_tests(parse_project(demo_root)["modules"])
    assert suite.engines["doctest"] >= 5 and suite.engines["property"] > 10
    for name, code in suite.files.items():
        compile(code, name, "exec")


def test_fix_mutable_default():
    out, _ = fix_mutable_default("def f(x, acc: list = []):\n    '''doc'''\n    acc.append(x)\n    return acc\n")
    ns = {}
    exec(out, ns)
    assert ns["f"](1) == [1] and ns["f"](2) == [2]


def test_fix_off_by_one():
    out, _ = fix_off_by_one("def f(xs):\n    for i in range(len(xs) + 1):\n        pass\n    return xs[len(xs)]\n")
    assert "range(len(xs))" in out and "xs[-1]" in out


def test_fix_sql_injection_param():
    src = "def q(c, n):\n    return c.execute(f\"SELECT * FROM t WHERE n = '{n}'\")\n"
    out, _ = fix_sql_injection(src, "?")
    assert "'SELECT * FROM t WHERE n = ?', (n,)" in out


def test_mutation_candidates_include_operator_swap():
    src = "def tier(q: int) -> float:\n    if q > 50:\n        return 0.1\n    return 0.0\n"
    fn = FunctionInfo("tier", "tier", "m.py", "m", 1, 4, ["q"], {"q": "int"}, {}, "float", None, False, None)
    descs = [d for _, d, _ in mutation_candidates(src, fn, 0, set(), {"AssertionError"}, 50)]
    assert any("`>` -> `>=`" in d for d in descs)


def test_compose_fixes_independent():
    original = "def a():\n    return 1\n\n\ndef b():\n    return 2\n"
    fixes = [{"fix_id": "1", "before_snippet": "def b():\n    return 2", "after_snippet": "def b():\n    return 3"}]
    out, conflicts = compose_fixes(original, fixes)
    assert "return 3" in out and "return 1" in out and not conflicts
