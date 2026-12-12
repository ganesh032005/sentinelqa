import pytest

from sentinelqa.pipeline import run_pipeline
from sentinelqa.sandbox import ExecutionNotPermitted, ExecutionPermit, LocalSandbox


def test_static_only_does_not_execute(demo_root, tmp_path):
    r = run_pipeline(demo_root, tmp_path / "out")
    assert r["execution"]["status"] == "awaiting_permission"
    assert r["generated_tests"]["count"] > 0
    assert any(f["rule_id"] == "SQA006" for f in r["findings"])


def test_sandbox_requires_permit(demo_root):
    with pytest.raises(ExecutionNotPermitted):
        LocalSandbox().run(demo_root, permit=None)  # type: ignore[arg-type]


def test_full_pipeline_repairs_demo(demo_root, tmp_path):
    before = {p: p.read_text() for p in demo_root.rglob("*.py")}
    permit = ExecutionPermit("demo", "pytest")
    r = run_pipeline(demo_root, tmp_path / "out", permit=permit, sandbox=LocalSandbox())
    ex = r["execution"]
    assert ex["after"]["passed"] > ex["baseline"]["passed"]
    fixed = {f["symbol"] for f in ex["fixes"] if f["verified"]}
    assert {"apply_discount", "bulk_discount_rate", "build_order", "find_product"} <= fixed
    assert all(not f["verification"].get("regressions") for f in ex["fixes"] if f["verified"])
    assert r["quality_after"]["overall"] > r["quality_before"]["overall"]
    # production code must never be modified
    assert before == {p: p.read_text() for p in demo_root.rglob("*.py")}
