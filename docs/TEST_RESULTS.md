# Test results

## Platform self-tests

```
$ pytest -v   (Python 3.13, local sandbox)
tests/test_api.py::test_api_flow PASSED
tests/test_api.py::test_api_token_enforced PASSED
tests/test_ingestion.py::test_zip_slip_rejected PASSED
tests/test_ingestion.py::test_zip_extracts_sources_only PASSED
tests/test_ingestion.py::test_clone_rejects_bad_urls[git@github.com:a/b.git] PASSED
tests/test_ingestion.py::test_clone_rejects_bad_urls[https://evil.example.com/a/b] PASSED
tests/test_ingestion.py::test_clone_rejects_bad_urls[file:///etc] PASSED
tests/test_ingestion.py::test_clone_rejects_bad_urls[https://github.com/a/b;rm] PASSED
tests/test_learning.py::test_rule_suppression PASSED
tests/test_learning.py::test_repair_scores_learn PASSED
tests/test_llm_integration.py::test_extract_json_handles_fences PASSED
tests/test_llm_integration.py::test_llm_review_and_fix_verified PASSED
tests/test_parser_metrics.py::test_parse_demo_project PASSED
tests/test_parser_metrics.py::test_complexity PASSED
tests/test_parser_metrics.py::test_duplication_finds_copy_paste PASSED
tests/test_parser_metrics.py::test_maintainability_bounds PASSED
tests/test_pipeline_e2e.py::test_static_only_does_not_execute PASSED
tests/test_pipeline_e2e.py::test_sandbox_requires_permit PASSED
tests/test_pipeline_e2e.py::test_full_pipeline_repairs_demo PASSED
tests/test_static_analysis.py::test_mutable_default_detected PASSED
tests/test_static_analysis.py::test_sql_injection_detected PASSED
tests/test_static_analysis.py::test_parameterised_sql_is_clean PASSED
tests/test_static_analysis.py::test_eval_and_shell PASSED
tests/test_static_analysis.py::test_hardcoded_secret_but_not_placeholders PASSED
tests/test_static_analysis.py::test_off_by_one_and_iteration_mutation PASSED
tests/test_static_analysis.py::test_incomplete_functions PASSED
tests/test_static_analysis.py::test_abstract_method_not_incomplete PASSED
tests/test_static_analysis.py::test_inconsistent_return PASSED
tests/test_static_analysis.py::test_unused_loop_var_not_flagged PASSED
tests/test_static_analysis.py::test_syntax_error_reported PASSED
tests/test_testgen_repair.py::test_generated_tests_compile PASSED
tests/test_testgen_repair.py::test_fix_mutable_default PASSED
tests/test_testgen_repair.py::test_fix_off_by_one PASSED
tests/test_testgen_repair.py::test_fix_sql_injection_param PASSED
tests/test_testgen_repair.py::test_mutation_candidates_include_operator_swap PASSED
tests/test_testgen_repair.py::test_compose_fixes_independent PASSED
============================= 36 passed in 35.22s ==============================
```

Coverage of the suite: unit tests for every static rule family, the parser, duplication and metrics,
ingestion hardening (zip-slip, malicious URLs), test generation (every generated file compiles),
each rule-based fixer, the mutation generator, fix composition, the learning loops, and the API
(the approval flow, token enforcement). There are end-to-end pipeline tests with no execution, with
local sandbox execution, and on the LLM path with a deterministic fake provider. One test asserts
**that the original source tree is byte-identical after a full repair run.**

## Demonstration on the deliberately defective codebase

Command: `sentinelqa analyze demo_project --allow-exec --sandbox local --llm offline`

| | Baseline | After verified fixes |
|---|---|---|
| Tests (7 shipped + 64 generated + 3 passing shipped) | 42 / 74 pass | 62 / 74 pass |
| Coverage (line + branch) | 59.2 % | 64.8 % |
| Security score | 43.8 | 70.8 |
| Reliability score | 22.8 | 62.3 |
| Overall | 42.2 (F) | 65.7 (D) |

Detection against `demo_project/KNOWN_DEFECTS.md`: **21 of 21 defects flagged.**

Verified fixes (each validated on its failing tests and then on the full suite, with 0 regressions):

| File | Function | Strategy | Change | Tests fixed |
|---|---|---|---|---|
| cart.py | cart_total | rule + mutation | `range(len(prices)+1)` → `range(len(prices))`, plus an empty guard | 6 |
| cart.py | last_item | rule + mutation | `items[len(items)]` → `items[-1]`, plus an empty-cart guard | 4 |
| pricing.py | apply_discount | mutation | `1 + percent/100` → `1 - percent/100` | 2 |
| pricing.py | average_order_value | mutation | empty-input guard returning 0.0 | 2 |
| pricing.py | bulk_discount_rate | mutation | `> 50` → `>= 50` | 2 |
| auth.py | load_settings | rule | `eval` → `ast.literal_eval` | 1 |
| cart.py | build_order | rule | mutable default → `None` | 1 |
| cart.py | remove_zero_quantities | rule | iterate over a copy | 1 |
| inventory.py | find_product | rule | f-string SQL → parameterised query | 1 |
| inventory.py | is_low_stock | rule | `is 0` → `== 0` | hardening |
| inventory.py | sync_inventory | rule | bare `except:` → `except Exception:` | hardening |
| auth.py | (module) | rule | hard-coded password → `os.environ.get` | hardening |

`verified_fixes.patch` applies cleanly to the original project with `patch -p1`. After it is
applied, the project's own suite goes from **7 failing to 2 failing**:
- `restock` needs new logic (`stock.get(sku, 0)`).
- `shipping_cost` is unimplemented.

Both are routed to the LLM fixer. `tests/test_llm_integration.py` demonstrates that path being
verified. Findings with no safe automatic fix (MD5 passwords, `random` tokens, `os.system`, the
complex `classify_customer`, the duplicated formatter) are reported with recommendations.

Artifacts: [`demo_results/report.html`](demo_results/report.html), `report.md`, `report.json`,
`verified_fixes.patch`.
