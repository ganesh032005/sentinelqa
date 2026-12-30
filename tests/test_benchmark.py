"""The benchmark judges everything else, so check the judge: its key, its reference and its held-out tests."""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("score", ROOT / "benchmarks" / "score.py")
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)
HELDOUT = [ROOT / "benchmarks" / "heldout" / "test_heldout.py"]


def test_key_matches_the_human_readable_one(demo_root):
    rows = re.findall(r"^\| (\d+) \|[^|]*\| ([^|]+) \|", (demo_root / "KNOWN_DEFECTS.md").read_text(), re.M)
    key = {d["id"]: d for d in score.KEY}
    assert len(rows) == len(key) == 21
    for number, symbols in rows:
        if symbols != "ADMIN_PASSWORD":
            assert key[int(number)]["symbols"] == symbols.split(" / ")


def test_reference_is_correct_and_original_is_not(demo_root):
    ref = score.run_tests(ROOT / "benchmarks" / "reference", HELDOUT)
    assert ref.passed == ref.total == 30
    assert score.run_tests(ROOT / "benchmarks" / "reference", sorted((demo_root / "tests").glob("test_*.py"))).failed == 0
    original = score.heldout_by_function(score.run_tests(demo_root, HELDOUT))
    assert not original["restock"] and not original["shipping_cost"] and original["add_tax"]


def test_llm_finding_gets_credit_only_when_it_names_the_defect():
    f = {"source": "llm", "file": "shopcart/inventory.py", "symbol": "restock", "message": "", "rule_id": "LLM001"}
    assert score.matching_defects(f | {"title": "KeyError for unknown SKU"}) == [11]
    assert score.matching_defects(f | {"title": "Negative quantity allowed"}) == []
