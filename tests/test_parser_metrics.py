from sentinelqa.metrics import detect_duplication, maintainability_index
from sentinelqa.parser import cyclomatic_complexity, parse_project


def test_parse_demo_project(demo_root):
    p = parse_project(demo_root)
    mods = {m.module: m for m in p["modules"]}
    assert "shopcart.pricing" in mods and mods["tests.test_pricing"].is_test
    assert "shopcart.pricing" in p["dependency_graph"]["tests.test_pricing"]
    names = {f.qualname for f in mods["shopcart.cart"].functions}
    assert {"build_order", "Cart.add"} <= names
    assert p["import_cycles"] == []


def test_complexity():
    import ast
    tree = ast.parse("def f(a, b):\n    if a and b:\n        return 1\n    for i in a:\n        pass\n    return 0\n")
    assert cyclomatic_complexity(tree.body[0]) == 4


def test_duplication_finds_copy_paste(demo_root):
    p = parse_project(demo_root)
    findings, stats = detect_duplication(p["modules"], p["trees"], demo_root)
    syms = {f.symbol for f in findings if f.rule_id == "SQD001"}
    assert syms & {"format_price", "format_amount"}
    assert stats["duplication_pct"] > 0


def test_maintainability_bounds():
    assert 0 <= maintainability_index("x = 1\n", 1, 1) <= 100
