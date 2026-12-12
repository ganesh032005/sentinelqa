import ast
import textwrap

from sentinelqa.models import ModuleInfo
from sentinelqa.static_analysis import analyze_module


def rules(src: str, path: str = "pkg/mod.py") -> set[str]:
    src = textwrap.dedent(src)
    m = ModuleInfo(path=path, module="pkg.mod", loc=len(src.splitlines()), imports=[])
    return {f.rule_id for f in analyze_module(m, ast.parse(src), src)}


def test_mutable_default_detected():
    assert "SQA003" in rules("def f(x, acc=[]):\n    acc.append(x)\n    return acc\n")


def test_sql_injection_detected():
    assert "SQA006" in rules("def q(c, n):\n    return c.execute(f\"SELECT * FROM t WHERE n='{n}'\")\n")


def test_parameterised_sql_is_clean():
    assert "SQA006" not in rules("def q(c, n):\n    return c.execute('SELECT * FROM t WHERE n=?', (n,))\n")


def test_eval_and_shell():
    r = rules("import os\ndef f(s):\n    os.system(f'ls {s}')\n    return eval(s)\n")
    assert {"SQA004", "SQA005"} <= r


def test_hardcoded_secret_but_not_placeholders():
    assert "SQA007" in rules("API_KEY = 'sk-live-1234567890'\n")
    assert "SQA007" not in rules("API_KEY = 'changeme'\n")
    assert "SQA007" not in rules("PASSWORD_FIELD = 'password123'\n")


def test_off_by_one_and_iteration_mutation():
    r = rules("""
    def f(xs):
        for i in range(len(xs) + 1):
            print(xs[i])
        for x in xs:
            xs.remove(x)
        return xs[len(xs)]
    """)
    assert {"SQA013", "SQA024"} <= r


def test_incomplete_functions():
    r = rules("def a():\n    pass\n\ndef b():\n    raise NotImplementedError\n")
    assert "SQA010" in r


def test_abstract_method_not_incomplete():
    r = rules("from abc import abstractmethod\nclass A:\n    @abstractmethod\n    def f(self):\n        ...\n")
    assert "SQA010" not in r


def test_inconsistent_return():
    assert "SQA015" in rules("def f(x):\n    if x:\n        return 1\n")


def test_unused_loop_var_not_flagged():
    assert "SQA028" not in rules("def f(n):\n    c = 0\n    for i in range(n):\n        c += 1\n    return c\n")


def test_syntax_error_reported():
    from sentinelqa.models import ModuleInfo
    m = ModuleInfo(path="x.py", module="x", loc=1, imports=[], parse_error="invalid syntax (line 1)")
    assert analyze_module(m, None, "def (")[0].rule_id == "SQA026"
