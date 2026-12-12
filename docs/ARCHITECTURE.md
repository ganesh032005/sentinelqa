# Architecture

```mermaid
flowchart LR
  U[Upload .zip / git URL / folder] --> I[Ingestion<br/>safe extract, allow-listed clone]
  I --> P[Parser<br/>AST inventory + dependency graph]
  P --> S[Static analysis<br/>25 CWE-tagged rules]
  P --> M[Metrics<br/>complexity, MI, clones]
  P --> L[LLM review<br/>risk-ranked functions]
  S & M & L --> F[(Findings)]
  P --> T[Test generation<br/>spec / property / LLM]
  T --> G{Execution<br/>approved?}
  G -- no --> R1[Static report<br/>awaiting permission]
  G -- yes --> B[Sandbox baseline run<br/>pytest + coverage]
  B --> FA[Failure analysis<br/>root cause, faulty line]
  FA --> RP[Repair engine<br/>rule → LLM → mutation search]
  RP -- each candidate --> V[Sandbox verify<br/>targets then full suite]
  V --> KB[(Knowledge base<br/>learned success rates)]
  KB --> RP
  RP --> VR[Verification re-run<br/>all verified fixes, coverage]
  VR --> Q[Quality report<br/>before/after score, patch]
  Q --> D[Dashboard: approve / reject fixes, feedback]
  D --> KB
```

## Pipeline phases

**Phase 1: no code execution.** `pipeline.static_phase`
1. `parser.parse_project` builds `ModuleInfo`/`FunctionInfo`: signatures, annotations, docstrings,
   McCabe complexity, nesting, source. It resolves relative imports into an internal module graph,
   detects external, undeclared and circular dependencies.
2. `static_analysis.analyze_module` is a single AST visitor that emits `Finding`s with severity,
   category, CWE, snippet, recommendation and confidence.
3. `metrics` computes the per-function maintainability index (Halstead volume + CC + LOC), Type-2
   clones (identifier- and literal-normalised AST hashes), and 6-line normalised block clones.
4. `review.review_functions` sends the riskiest functions to the LLM. Ranking uses complexity, existing
   findings and risky names. Responses must be JSON, are line-clamped and confidence-filtered, then
   de-duplicated against static findings.
5. `testgen.generate_tests` writes tests to `sentinel_generated_tests/` in a **shadow copy**:
   - *spec*: `>>>` examples in docstrings become assertions or `pytest.raises`;
   - *property*: determinism (finds hidden shared state), no input mutation, and no crash
     (`ZeroDivisionError`, `IndexError`, …) on type-directed boundary values; explicit validation errors
     are allowed;
   - *LLM*: tests written from the intent of the name and docstring, screened for forbidden APIs.

**Phase 2: requires an `ExecutionPermit`.**
6. `sandbox.*Sandbox.run` copies the workspace to a temp dir, runs `coverage run -m pytest`, parses
   JUnit XML and coverage JSON, then destroys the copy.
7. `failures.analyze_failures` finds the deepest project frame in the traceback (or uses the
   generated-test → symbol map), classifies the exception, extracts expected vs actual, and links static
   findings on the same function. With an LLM, it adds a model-written root cause.
8. `repair.RepairEngine` runs per faulty function, functions with failing tests first:
   - **rule**: AST-located text rewrites (mutable default, off-by-one, bare except, `is` literal,
     iterate-copy, `eval` → `literal_eval`, f-string SQL → parameterised, secret → env var);
   - **llm**: corrected function proposed by the model;
   - **mutation**: comparison, arithmetic and boolean operator swaps, ±1 constants and range bounds,
     and empty-input guards. Candidates are ordered by suspicious lines and by the knowledge base's
     learned success rate. Up to 3 edits are accepted by hill-climbing.
   A candidate is **accepted only if** it makes more target tests pass *and* the full suite shows
   **no new failures** compared with the baseline. Verified fixes stay in the scratch copy, so later
   fixes are validated on top of them.
9. All verified fixes are applied to `verified/` and the full suite runs again with coverage. Static
   analysis runs again on the patched code to compute resolved findings and the after-score.

## Scoring

Each component is on a 0–100 scale. Security and reliability use exponential decay over
severity- and confidence-weighted defect density per KSLOC. Maintainability is the MI minus a
duplication penalty. Tests is the pass rate. Coverage is line+branch coverage. Overall is a weighted
mean (security 25, reliability 30, maintainability 15, tests 15, coverage 15). Grades run from A to F.
The quality gate fails on any critical finding or failing test, or on a score below 70.

## Persistence

SQLite (WAL) stores projects, analyses, fix decisions, finding feedback and an append-only audit
log. Reports and shadow copies live under `SENTINEL_DATA_DIR/reports/<analysis>/`. The knowledge base
is `knowledge.json`, written atomically.

## Extending

- New rule: add a check in `_Analyzer` that emits a `Finding` with a unique `SQAxxx` ID.
- New repair: add a `fix_*` function and register it in `RULE_FIXERS`.
- New LLM: subclass `LLMProvider` and implement `complete()`.
- New language: provide a parser that produces `ModuleInfo`, a rule set and a runner. The pipeline,
  scoring, dashboard and learning stay language-agnostic.
