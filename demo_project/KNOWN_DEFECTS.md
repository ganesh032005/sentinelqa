# Answer key - intentionally introduced defects

| # | File | Symbol | Defect | Type |
|---|------|--------|--------|------|
| 1 | shopcart/pricing.py | apply_discount | `1 + percent/100` should be `1 - percent/100` | logic |
| 2 | shopcart/pricing.py | bulk_discount_rate | `> 50` should be `>= 50` (boundary) | logic |
| 3 | shopcart/pricing.py | average_order_value | ZeroDivisionError on empty list (doc says 0.0) | edge case |
| 4 | shopcart/pricing.py / shipping.py | format_price / format_amount | copy-pasted function | duplication |
| 5 | shopcart/cart.py | build_order | mutable default argument shares state between calls | logic |
| 6 | shopcart/cart.py | remove_zero_quantities | list mutated while iterating, skips items and mutates input | logic |
| 7 | shopcart/cart.py | last_item | `items[len(items)]` off-by-one; empty cart crashes | logic |
| 8 | shopcart/cart.py | cart_total | `range(len(prices) + 1)` off-by-one | logic |
| 9 | shopcart/cart.py | Cart.find | implicit `None` return path | logic |
| 10 | shopcart/inventory.py | find_product | SQL built with f-string (injection; breaks on apostrophes) | security |
| 11 | shopcart/inventory.py | restock | KeyError for new SKUs | logic |
| 12 | shopcart/inventory.py | is_low_stock | `is 0` identity comparison | logic |
| 13 | shopcart/inventory.py | sync_inventory | bare `except: pass` hides errors | reliability |
| 14 | shopcart/auth.py | ADMIN_PASSWORD | hardcoded credential | security |
| 15 | shopcart/auth.py | hash_password | MD5 for passwords | security |
| 16 | shopcart/auth.py | generate_reset_token | non-cryptographic randomness | security |
| 17 | shopcart/auth.py | load_settings | `eval` on input | security |
| 18 | shopcart/auth.py | export_report | shell command built from input | security |
| 19 | shopcart/shipping.py | shipping_cost | not implemented (raises NotImplementedError) | incomplete |
| 20 | shopcart/shipping.py | estimate_delivery_days | body is `pass` | incomplete |
| 21 | shopcart/shipping.py | classify_customer | very high complexity, 6 params | maintainability |

Failing tests shipped with the project: `test_discount_quarter`, `test_bulk_tier_boundaries`,
`test_cart_total`, `test_build_order_twice_is_independent`, `test_find_product_with_apostrophe`,
`test_restock_new_sku`, `test_standard_shipping`.
