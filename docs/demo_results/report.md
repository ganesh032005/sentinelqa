# SentinelQA Quality Report - demo_project
_Generated 2026-12-12 19:04 UTC · SentinelQA 1.0.0 · LLM: offline (deterministic-engines)_

## Summary

- **Files analysed:** 10 (6 source, 4 test) · **Functions:** 28 · **SLOC:** 213
- **Quality score:** 42.2 (F) → **65.7 (D)** after verified fixes
- **Findings:** 2 critical, 18 high, 9 medium, 0 low, 2 info
- **Duplication:** 12.1% · **Avg maintainability index:** 63.1
- **Generated tests:** 64 (doctest: 6, property: 58, llm: 0)
- **Tests before:** 42/74 passed, coverage 59.2%
- **Tests after verified fixes:** 62/74 passed, coverage 64.8%
- **Sandbox:** local · network isolated (netns) · 40 isolated runs

## Score breakdown

| Component | Before | After |
|---|---|---|
| security | 43.8 | 70.8 |
| reliability | 22.8 | 62.3 |
| maintainability | 46.5 | 47.0 |
| tests | 56.8 | 83.8 |
| coverage | 59.2 | 64.8 |

## Defects by severity

### Critical (2)

| Rule | Location | Issue | Recommendation |
|---|---|---|---|
| SQA005 / CWE-78 | `shopcart/auth.py:23` `export_report` | Shell command execution: `os.system` runs through a shell with a dynamically built command. | Pass an argument list to subprocess without shell=True. |
| SQA006 / CWE-89 | `shopcart/inventory.py:17` `find_product` | SQL injection: SQL query is built with string formatting/concatenation. | Use parameterised queries (`cursor.execute(sql, params)`). |

### High (7)

| Rule | Location | Issue | Recommendation |
|---|---|---|---|
| SQA007 / CWE-798 | `shopcart/auth.py:6` | Hardcoded secret: `ADMIN_PASSWORD` appears to contain a hardcoded credential. | Load secrets from environment variables or a secret manager. |
| SQA004 / CWE-95 | `shopcart/auth.py:19` `load_settings` | Use of eval(): `eval()` executes arbitrary code; with untrusted input this is code injection. | Use `ast.literal_eval`, a parser, or an explicit dispatch table. |
| SQA003 | `shopcart/cart.py:4` `build_order` | Mutable default argument: `build_order` uses a mutable default ([]); it is shared across calls. | Use `None` as the default and create the object inside the function. |
| SQA024 | `shopcart/cart.py:19` `remove_zero_quantities` | Collection modified during iteration: `quantities.remove()` is called while iterating over `quantities`; items get skipped. | Iterate over a copy (`list(x)`) or build a new collection. |
| SQA013 / CWE-193 | `shopcart/cart.py:29` `last_item` | Probable off-by-one: `items[len(items)]` is always out of range. | The last element is at index `len(x) - 1` (or use `x[-1]`). |
| SQA013 / CWE-193 | `shopcart/cart.py:35` `cart_total` | Probable off-by-one: `range(len(prices) + 1)` iterates one past the last valid index. | Use `range(len(seq))` or iterate the sequence directly. |
| SQA010 | `shopcart/shipping.py:4` `shipping_cost` | Incomplete function: `shipping_cost` has no implementation (body is `raise NotImplementedError`). | Implement the function or mark it abstract; callers will get wrong results or crash. |

### Medium (9)

| Rule | Location | Issue | Recommendation |
|---|---|---|---|
| SQA017 / CWE-327 | `shopcart/auth.py:10` `hash_password` | Weak hash algorithm: `hashlib.md5` is not suitable for passwords or integrity against attackers. | Use hashlib.sha256 / bcrypt / argon2 for passwords. |
| SQA018 / CWE-330 | `shopcart/auth.py:14` `generate_reset_token` | Insecure randomness: `random` is predictable; do not use it for security tokens. | Use the `secrets` module. |
| SQA015 | `shopcart/cart.py:54` `Cart.find` | Inconsistent return paths: `Cart.find` returns a value on some paths but implicitly returns None on others. | Make every path return an explicit value (or raise). |
| SQA014 | `shopcart/inventory.py:29` `is_low_stock` | Identity comparison with literal: `qty is 0` compares identity, not value; result depends on interning. | Use `==` / `!=`. |
| SQA001 / CWE-396 | `shopcart/inventory.py:38` `sync_inventory` | Bare except: Bare `except:` also catches KeyboardInterrupt/SystemExit and hides real errors. | Catch specific exception types. |
| SQA010 | `shopcart/shipping.py:10` `estimate_delivery_days` | Incomplete function: `estimate_delivery_days` has no implementation (body is `pass`). | Implement the function or mark it abstract; callers will get wrong results or crash. |
| SQD001 | `shopcart/shipping.py:15` `format_amount` | Duplicated function: `format_amount` is structurally identical to `format_price` (shopcart/pricing.py:58). | Extract the shared logic into one function and reuse it. |
| SQM001 | `shopcart/shipping.py:26` `classify_customer` | High cyclomatic complexity: `classify_customer` has complexity 17 (threshold 10). | Split into smaller functions; replace conditionals with lookup tables or polymorphism. |
| SQM004 | `shopcart/shipping.py:26` `classify_customer` | Deep nesting: `classify_customer` nests 5 levels deep. | Use guard clauses / early returns to flatten the logic. |

### Info (2)

| Rule | Location | Issue | Recommendation |
|---|---|---|---|
| SQA022 | `shopcart/shipping.py:6` | TODO marker: implement the new tariff |  |
| SQM005 | `shopcart/shipping.py:26` `classify_customer` | Missing docstring: Public function `classify_customer` has no docstring. | Document purpose, parameters and return value. |

## Failed tests - root-cause analysis

- **sentinel_generated_tests.test_gen_shopcart_auth::test_prop_load_settings_deterministic** - `NameError` in `load_settings` (shopcart/auth.py:19, confidence 0.85)  
  Reference to an undefined name - a typo or missing import. Static analysis flagged the same function: Use of eval().
- **sentinel_generated_tests.test_gen_shopcart_cart::test_spec_remove_zero_quantities** - `AssertionError` in `remove_zero_quantities` (shopcart/cart.py:11, confidence 0.65)  
  `remove_zero_quantities` produced [3, 0, 5] but the test expects [3, 5]. The function returned a value different from the specification/expected behaviour - a logic error such as a wrong operator, wrong constant or wrong boundary. Static analysis flagged the same function: Collection modified during iteration.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_spec_last_item** - `IndexError` in `last_item` (shopcart/cart.py:29, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_last_item_deterministic** - `IndexError` in `last_item` (shopcart/cart.py:29, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_last_item_no_input_mutation** - `IndexError` in `last_item` (shopcart/cart.py:29, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_last_item_edge_items_0** - `IndexError` in `last_item` (shopcart/cart.py:29, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_cart_total_deterministic** - `IndexError` in `cart_total` (shopcart/cart.py:36, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_cart_total_no_input_mutation** - `IndexError` in `cart_total` (shopcart/cart.py:36, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_cart_total_edge_prices_0** - `IndexError` in `cart_total` (shopcart/cart.py:36, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_cart_total_edge_prices_1** - `IndexError` in `cart_total` (shopcart/cart.py:36, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_cart_total_edge_quantities_0** - `IndexError` in `cart_total` (shopcart/cart.py:36, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_cart::test_prop_cart_total_edge_quantities_1** - `IndexError` in `cart_total` (shopcart/cart.py:36, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_deterministic** - `KeyError` in `restock` (shopcart/inventory.py:23, confidence 0.85)  
  Dictionary accessed with a key that may be missing; use .get() or validate input.
- **sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_no_input_mutation** - `KeyError` in `restock` (shopcart/inventory.py:23, confidence 0.85)  
  Dictionary accessed with a key that may be missing; use .get() or validate input.
- **sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_edge_stock_0** - `KeyError` in `restock` (shopcart/inventory.py:23, confidence 0.85)  
  Dictionary accessed with a key that may be missing; use .get() or validate input.
- **sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_edge_sku_0** - `KeyError` in `restock` (shopcart/inventory.py:23, confidence 0.85)  
  Dictionary accessed with a key that may be missing; use .get() or validate input.
- **sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_edge_qty_0** - `KeyError` in `restock` (shopcart/inventory.py:23, confidence 0.85)  
  Dictionary accessed with a key that may be missing; use .get() or validate input.
- **sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_edge_qty_1** - `KeyError` in `restock` (shopcart/inventory.py:23, confidence 0.85)  
  Dictionary accessed with a key that may be missing; use .get() or validate input.
- **sentinel_generated_tests.test_gen_shopcart_pricing::test_spec_apply_discount** - `AssertionError` in `apply_discount` (shopcart/pricing.py:4, confidence 0.65)  
  `apply_discount` produced 220.0 but the test expects 180.0. The function returned a value different from the specification/expected behaviour - a logic error such as a wrong operator, wrong constant or wrong boundary.
- **sentinel_generated_tests.test_gen_shopcart_pricing::test_spec_bulk_discount_rate** - `AssertionError` in `bulk_discount_rate` (shopcart/pricing.py:17, confidence 0.65)  
  `bulk_discount_rate` produced 0.05 but the test expects 0.1. The function returned a value different from the specification/expected behaviour - a logic error such as a wrong operator, wrong constant or wrong boundary.
- **sentinel_generated_tests.test_gen_shopcart_pricing::test_spec_average_order_value** - `ZeroDivisionError` in `average_order_value` (shopcart/pricing.py:46, confidence 0.85)  
  Division by a value that can be zero (typically the length of an empty collection or a zero quantity) without a guard.
- **sentinel_generated_tests.test_gen_shopcart_pricing::test_prop_average_order_value_edge_totals_0** - `ZeroDivisionError` in `average_order_value` (shopcart/pricing.py:46, confidence 0.85)  
  Division by a value that can be zero (typically the length of an empty collection or a zero quantity) without a guard.
- **sentinel_generated_tests.test_gen_shopcart_shipping::test_prop_shipping_cost_deterministic** - `NotImplementedError` in `shipping_cost` (shopcart/shipping.py:7, confidence 0.85)  
  The function is a stub and has not been implemented yet. Static analysis flagged the same function: Incomplete function.
- **sentinel_generated_tests.test_gen_shopcart_shipping::test_prop_shipping_cost_edge_weight_kg_0** - `NotImplementedError` in `shipping_cost` (shopcart/shipping.py:7, confidence 0.85)  
  The function is a stub and has not been implemented yet. Static analysis flagged the same function: Incomplete function.
- **sentinel_generated_tests.test_gen_shopcart_shipping::test_prop_shipping_cost_edge_weight_kg_1** - `NotImplementedError` in `shipping_cost` (shopcart/shipping.py:7, confidence 0.85)  
  The function is a stub and has not been implemented yet. Static analysis flagged the same function: Incomplete function.
- **tests.test_cart::test_cart_total** - `IndexError` in `cart_total` (shopcart/cart.py:36, confidence 0.85)  
  Sequence indexed outside its bounds - an off-by-one loop/limit or an empty sequence. Static analysis flagged the same function: Probable off-by-one.
- **tests.test_cart::test_build_order_twice_is_independent** - `AssertionError` in `build_order` (shopcart/cart.py:4, confidence 0.65)  
  The function returned a value different from the specification/expected behaviour - a logic error such as a wrong operator, wrong constant or wrong boundary. Static analysis flagged the same function: Mutable default argument.
- **tests.test_inventory::test_find_product_with_apostrophe** - `OperationalError` in `find_product` (shopcart/inventory.py:17, confidence 0.85)  
  Unhandled OperationalError. Static analysis flagged the same function: SQL injection.
- **tests.test_inventory::test_restock_new_sku** - `KeyError` in `restock` (shopcart/inventory.py:23, confidence 0.85)  
  Dictionary accessed with a key that may be missing; use .get() or validate input.
- **tests.test_pricing::test_discount_quarter** - `AssertionError` in `apply_discount` (shopcart/pricing.py:4, confidence 0.65)  
  `apply_discount` produced 100.0 but the test expects 60.0. The function returned a value different from the specification/expected behaviour - a logic error such as a wrong operator, wrong constant or wrong boundary.
- **tests.test_pricing::test_bulk_tier_boundaries** - `AssertionError` in `bulk_discount_rate` (shopcart/pricing.py:17, confidence 0.65)  
  `bulk_discount_rate` produced 0.05 but the test expects 0.1. The function returned a value different from the specification/expected behaviour - a logic error such as a wrong operator, wrong constant or wrong boundary.
- **tests.test_shipping::test_standard_shipping** - `NotImplementedError` in `shipping_cost` (shopcart/shipping.py:7, confidence 0.85)  
  The function is a stub and has not been implemented yet. Static analysis flagged the same function: Incomplete function.

## Suggested fixes

### shopcart/cart.py · `cart_total` - ✅ verified (rule+mutation-search)

Fix off-by-one index/range bound; Mutation repair: add empty-input guard: return 0.0 when `quantities` is empty - partial: 6/7 related failing tests now pass; the rest need human/LLM review

Fixed tests: 6 · regressions: 0

```diff
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -32,6 +32,8 @@
 def cart_total(prices: list[float], quantities: list[int]) -> float:
     """Sum of price * quantity for every line in the cart."""
+    if not quantities:
+        return 0.0
     total = 0.0
-    for i in range(len(prices) + 1):
+    for i in range(len(prices)):
         total += prices[i] * quantities[i]
     return round(total, 2)
```

### shopcart/cart.py · `last_item` - ✅ verified (rule+mutation-search)

Fix off-by-one index/range bound; Mutation repair: add empty-input guard: return '' when `items` is empty

Fixed tests: 4 · regressions: 0

```diff
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -27,5 +27,7 @@
     'book'
     """
-    return items[len(items)]
+    if not items:
+        return ''
+    return items[-1]
```

### shopcart/pricing.py · `apply_discount` - ✅ verified (mutation-search)

Mutation repair: `+` -> `-` on line 14

Fixed tests: 2 · regressions: 0

```diff
--- a/shopcart/pricing.py
+++ b/shopcart/pricing.py
@@ -12,5 +12,5 @@
     if percent < 0 or percent > 100:
         raise ValueError("percent must be between 0 and 100")
-    return round(price * (1 + percent / 100), 2)
+    return round(price * (1 - percent / 100), 2)
```

### shopcart/pricing.py · `average_order_value` - ✅ verified (mutation-search)

Mutation repair: add empty-input guard: return 0.0 when `totals` is empty

Fixed tests: 2 · regressions: 0

```diff
--- a/shopcart/pricing.py
+++ b/shopcart/pricing.py
@@ -44,4 +44,6 @@
     0.0
     """
+    if not totals:
+        return 0.0
     return round(sum(totals) / len(totals), 2)
```

### shopcart/pricing.py · `bulk_discount_rate` - ✅ verified (mutation-search)

Mutation repair: `>` -> `>=` on line 31

Fixed tests: 2 · regressions: 0

```diff
--- a/shopcart/pricing.py
+++ b/shopcart/pricing.py
@@ -29,5 +29,5 @@
     if quantity >= 100:
         return 0.15
-    if quantity > 50:
+    if quantity >= 50:
         return 0.10
     if quantity >= 10:
```

### shopcart/auth.py · `load_settings` - ✅ verified (rule)

Replace eval() with ast.literal_eval()

Fixed tests: 1 · regressions: 0

```diff
--- a/shopcart/auth.py
+++ b/shopcart/auth.py
@@ -1,3 +1,4 @@
 """Authentication helpers."""
+import ast
 import hashlib
 import os
@@ -17,5 +18,5 @@
 def load_settings(text: str) -> dict:
     """Parse a settings dict literal such as "{'theme': 'dark'}"."""
-    return eval(text)
+    return ast.literal_eval(text)
```

### shopcart/cart.py · `build_order` - ✅ verified (rule)

Replace mutable default argument(s) with None and create a fresh object per call

Fixed tests: 1 · regressions: 0

```diff
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -2,6 +2,8 @@
 
 
-def build_order(items: list[str], extras: list = []) -> list[str]:
+def build_order(items: list[str], extras: list | None = None) -> list[str]:
     """Return the order lines: the items followed by any extras (gift wrap, etc.)."""
+    if extras is None:
+        extras = []
     for item in items:
         extras.append(item)
```

### shopcart/cart.py · `remove_zero_quantities` - ✅ verified (rule)

Iterate over a copy of the collection being modified

Fixed tests: 1 · regressions: 0

```diff
--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -17,5 +17,5 @@
     [3, 5]
     """
-    for q in quantities:
+    for q in list(quantities):
         if q == 0:
             quantities.remove(q)
```

### shopcart/inventory.py · `find_product` - ✅ verified (rule)

Use a parameterised SQL query instead of string interpolation

Fixed tests: 1 · regressions: 0

```diff
--- a/shopcart/inventory.py
+++ b/shopcart/inventory.py
@@ -15,5 +15,5 @@
 def find_product(conn: sqlite3.Connection, name: str):
     """Return (name, qty) for a product or None."""
-    cur = conn.execute(f"SELECT name, qty FROM products WHERE name = '{name}'")
+    cur = conn.execute('SELECT name, qty FROM products WHERE name = ?', (name,))
     return cur.fetchone()
```

### shopcart/inventory.py · `is_low_stock` - ✅ verified (rule)

Compare values with == instead of identity

Fixed tests: 0 · regressions: 0

```diff
--- a/shopcart/inventory.py
+++ b/shopcart/inventory.py
@@ -27,5 +27,5 @@
 def is_low_stock(qty: int, threshold: int = 5) -> bool:
     """True when stock is at or below the reorder threshold."""
-    if qty is 0:
+    if qty == 0:
         return True
     return qty <= threshold
```

### shopcart/inventory.py · `sync_inventory` - ✅ verified (rule)

Catch Exception instead of using a bare except

Fixed tests: 0 · regressions: 0

```diff
--- a/shopcart/inventory.py
+++ b/shopcart/inventory.py
@@ -36,4 +36,4 @@
         for name, qty in rows:
             add_product(conn, name, qty)
-    except:
+    except Exception:
         pass
```

### shopcart/auth.py · `module` - ✅ verified (rule)

Move hardcoded secret(s) to environment variables

Fixed tests: 0 · regressions: 0

```diff
--- a/shopcart/auth.py
+++ b/shopcart/auth.py
@@ -5,5 +5,5 @@
 import random
 
-ADMIN_PASSWORD = "sup3r-s3cret-2024"
+ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
```

## Remaining failures after verification (12)

- sentinel_generated_tests.test_gen_shopcart_cart::test_prop_cart_total_edge_quantities_1
- sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_deterministic
- sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_no_input_mutation
- sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_edge_stock_0
- sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_edge_sku_0
- sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_edge_qty_0
- sentinel_generated_tests.test_gen_shopcart_inventory::test_prop_restock_edge_qty_1
- sentinel_generated_tests.test_gen_shopcart_shipping::test_prop_shipping_cost_deterministic
- sentinel_generated_tests.test_gen_shopcart_shipping::test_prop_shipping_cost_edge_weight_kg_0
- sentinel_generated_tests.test_gen_shopcart_shipping::test_prop_shipping_cost_edge_weight_kg_1
- tests.test_inventory::test_restock_new_sku
- tests.test_shipping::test_standard_shipping

These need a human or an LLM-backed run (e.g. unimplemented functions, fixes needing new logic).

## Dependencies

- External packages: none
- Undeclared: none · Import cycles: 0

## Coverage by file

| File | Coverage | Missing lines |
|---|---|---|
| shopcart/__init__.py | 100.0% | 0 |
| shopcart/auth.py | 86.7% | 2 |
| shopcart/cart.py | 86.5% | 3 |
| shopcart/inventory.py | 74.1% | 5 |
| shopcart/pricing.py | 94.7% | 1 |
| shopcart/shipping.py | 20.3% | 26 |

---
_The platform never modifies the submitted code. Fixes are applied only to sandboxed copies; apply `verified_fixes.patch` yourself after review._