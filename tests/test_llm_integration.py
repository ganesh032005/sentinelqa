"""LLM path tested with a deterministic fake provider (no network)."""
import json

from sentinelqa.llm.providers import LLMProvider, extract_json
from sentinelqa.pipeline import run_pipeline
from sentinelqa.sandbox import ExecutionPermit, LocalSandbox

RESTOCK_FIX = '''def restock(stock: dict[str, int], sku: str, qty: int) -> dict[str, int]:
    """Add `qty` units of `sku`. Unknown SKUs are created."""
    stock[sku] = stock.get(sku, 0) + qty
    return stock'''

SHIPPING_FIX = '''def shipping_cost(weight_kg: float, express: bool = False) -> float:
    """Rs. 40 base + Rs. 15 per kg; express doubles the cost."""
    cost = 40 + 15 * weight_kg
    return cost * 2 if express else cost'''


class FakeLLM(LLMProvider):
    name, model = "fake", "fake-1"
    calls: list[str] = []

    def complete(self, system, user, max_tokens=2000):
        self.calls.append(system[:20])
        if "repair Python functions" in system:
            if "def restock" in user:
                return json.dumps({"fixed_function": RESTOCK_FIX, "summary": "Default missing SKUs to 0"})
            if "def shipping_cost" in user:
                return json.dumps({"fixed_function": SHIPPING_FIX, "summary": "Implement the tariff"})
            return "{}"
        if "senior Python reviewer" in system and "def export_report" in user:
            return json.dumps([{"line": 23, "title": "Command injection via report name", "severity": "critical",
                                "category": "security", "explanation": "name is interpolated into a shell command",
                                "cwe": "CWE-78", "recommendation": "use subprocess with a list", "confidence": 0.9}])
        return "[]"


def test_extract_json_handles_fences():
    assert extract_json("```json\n{\"a\": 1}\n```") == {"a": 1}
    assert extract_json("Sure! [1, 2]") == [1, 2]


def test_llm_review_and_fix_verified(demo_root, tmp_path):
    r = run_pipeline(demo_root, tmp_path / "out", provider=FakeLLM(), permit=ExecutionPermit("d", "t"),
                     sandbox=LocalSandbox())
    assert any(f["source"] == "llm" and f["symbol"] == "export_report" for f in r["findings"])
    fixes = {f["symbol"]: f for f in r["execution"]["fixes"]}
    assert fixes["restock"]["verified"] and fixes["restock"]["strategy"] == "llm"
    assert fixes["shipping_cost"]["verified"]
    remaining = r["execution"]["remaining_failures"]
    assert "tests.test_inventory::test_restock_new_sku" not in remaining
    assert "tests.test_shipping::test_standard_shipping" not in remaining
