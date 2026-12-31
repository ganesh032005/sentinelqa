# SentinelQA: a self-learning AI system for software testing and bug detection

SentinelQA is a software quality platform. It analyses Python source code, finds defects and security
weaknesses, writes unit tests, runs them in an isolated sandbox, explains why they fail, and proposes
fixes. A fix is reported as working only after the tests are run again and pass. It combines
**static analysis**, **automated testing** and **LLM-based code understanding**. It also
**learns from every run** and from developer feedback.

> The platform never modifies your code. Tests run only after you give explicit permission, and only
> inside a sandbox. Fixes are applied to throw-away copies. You download a patch and apply it yourself.

**Live demo:** https://sentinelqa-kegz.onrender.com (free instance, so the first load after it has been idle takes about a minute)

![Dashboard](docs/screenshots/dashboard.png)

## Demo results (deliberately defective codebase, offline mode, no LLM)

`demo_project/` is a small e-commerce library. It contains **21 intentionally introduced defects** and
**7 failing tests**. The answer key is in `demo_project/KNOWN_DEFECTS.md`.

| Metric | Before | After verified fixes |
|---|---|---|
| Known defects detected | **21 / 21** | – |
| Tests passing (existing + generated) | 42 / 74 | **62 / 74** |
| Original failing tests | 7 | **2** (both need new logic, so an LLM or a human has to write them) |
| Line + branch coverage | 59.2 % | 64.8 % |
| Quality score | 42.2 (F) | 65.7 (D) |
| Regressions introduced | – | **0** |

The run produced **12 sandbox-verified fixes**. They came from deterministic rule rewrites and from
mutation-based search, and no LLM was used. The whole run takes about 15 seconds and 40 isolated
sandbox executions. Full outputs are in [`docs/demo_results/`](docs/demo_results). They include the
report (HTML, Markdown and JSON) and `verified_fixes.patch`. The patch applies cleanly with `patch -p1`.

The two failures that remain are `restock` (KeyError for new SKUs) and `shipping_cost` (not
implemented). Both need new logic, which is the LLM's job. `tests/test_llm_integration.py` shows the
LLM path producing those fixes and getting them verified, but with a **fake** provider that returns
prepared answers. Results with a real LLM have not been measured yet.

### Are the verified fixes really correct?

"Verified" means the visible tests pass. To check more than that, `benchmarks/` has 30 held-out tests
that SentinelQA never sees. They run on the repaired code afterwards.

| Held-out check (offline mode) | Result |
|---|---|
| Held-out tests passing | 13 / 30 before, **22 / 30** after |
| Verified fixes that fail a held-out test | **3 of 12** |

The three incomplete fixes are:
- `build_order`: the shared default is gone, but extras still come before items and the caller's list is still changed.
- `remove_zero_quantities`: the result is right, but the caller's list is still changed.
- `sync_inventory`: `except:` became `except Exception:`, which still hides every error.

Run the benchmark with `benchmarks/run.sh 0` (offline only) or `benchmarks/run.sh 3` (offline plus three LLM
runs). Every run starts with an empty knowledge base, so no run benefits from an earlier one.

## How the requirements map to modules

| # | Requirement | Where |
|---|---|---|
| 1 | Accept repositories or uploaded projects | `ingestion.py`: zip upload with zip-slip, bomb and symlink checks; HTTPS git clone from an allow-list, with hooks and submodules disabled; local folders |
| 2 | Parse source, identify dependencies | `parser.py`: AST inventory, internal module graph, external packages, undeclared deps, import cycles |
| 3 | Static code analysis | `static_analysis.py`: 25 rules, CWE-tagged (injection, eval, shell, secrets, unsafe deserialisation, TLS, off-by-one, mutable defaults, unreachable code, incomplete code and more) |
| 4 | LLM logic and security review | `review.py` + `llm/`: Anthropic, OpenAI or any compatible endpoint, Ollama; risk-ranked review budget; JSON-validated output |
| 5 | Automatic unit-test generation | `testgen.py`: docstring-spec mining, property and robustness tests, LLM intent tests |
| 6 | Secure, isolated execution | `sandbox.py`: Docker (no network, read-only, caps dropped, non-root, limits) or a local fallback (netns, rlimits, scrubbed env, temp copy) |
| 7 | Analyse failures, suggest fixes | `failures.py` (root cause, faulty line, expected vs actual) + `repair.py` |
| 8 | Duplication and maintainability | `metrics.py`: Type-2 structural clones, block clones, complexity, nesting, maintainability index |
| 9 | Quality and coverage reports | `scoring.py`, `report.py`: line and branch coverage, before/after scores, HTML, Markdown and JSON |
| 10 | Developer dashboard | `web/`: severity, defects, failures, diffs with approve/reject, coverage, dependencies, learning |
| ★ | Re-run tests to verify corrections | Every candidate is validated on its failing tests, then on the whole suite (no regressions allowed) |
| ★ | No automatic changes to production code; permission controls | `ExecutionPermit` gate, approval endpoint, audit log, patch export only |

### What makes it "self-learning"

`learning.py` keeps a knowledge base with two feedback loops.
1. **Repair-strategy learning.** Each sandbox-validated repair attempt is recorded by failure signature
   and mutation kind. Candidates are then ordered by their smoothed success rate, so later runs find
   fixes in fewer sandbox executions.
2. **Rule-precision learning.** Developers mark findings ✓ or ✗ in the dashboard. A Beta posterior for
   each rule scales finding confidence. Rules that are consistently wrong in your codebase are
   suppressed automatically.

## Quick start

```bash
pip install -e .                       # Python 3.10+
# Analyse the demo end to end (offline engines, local sandbox):
sentinelqa analyze demo_project --allow-exec --sandbox local --llm offline --out demo_report
open demo_report/report.html

# Dashboard and API
sentinelqa serve                       # http://127.0.0.1:8000  (OpenAPI docs at /docs)
```

**With an LLM.** Set one key and the platform picks it up automatically:
```bash
export ANTHROPIC_API_KEY=...           # or OPENAI_API_KEY=..., or OLLAMA_HOST=http://localhost:11434
sentinelqa analyze https://github.com/owner/repo --allow-exec
```
The command line reads environment variables, not `.env`. To use a `.env` file (ignored by git), load it first with
`set -a; source .env; set +a`. `.env.example` shows the settings for Groq and other OpenAI-compatible services.

The report shows how many LLM calls succeeded and failed, and why each rejected LLM suggestion was rejected.
`llm_trace.jsonl`, next to the report, holds every prompt and reply. It contains your source code, so treat it as private.

**Production setup (Docker sandbox):**
```bash
cp .env.example .env                   # set SENTINEL_API_TOKEN and an LLM key
docker compose up --build              # builds the sandbox runner image plus the API
```

**Free cloud deploy (Render).** The repo includes `render.yaml`. On Render choose
New → Blueprint and pick this repo. The deployment runs in **demo mode**: anyone can upload code and
get static analysis, generated tests and reports. Running tests in the sandbox requires
`SENTINEL_EXEC_TOKEN`, which Render generates; you find it in the service's Environment tab and paste
it into the dashboard. Free instances sleep after 15 idle minutes and keep no data between restarts.

**CI quality gate.** `sentinelqa analyze . --allow-exec --fail-under 70` exits with code 2 when the
score is below 70.

## API (summary)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/projects/upload` | Upload a .zip |
| POST | `/api/projects/git` | Clone `{url, ref}` |
| POST | `/api/projects/{id}/analyses` | Start an analysis `{llm_provider, allow_execution, repair}` |
| POST | `/api/analyses/{id}/approve-execution` | Human approval gate, which runs the sandbox phase |
| GET | `/api/analyses/{id}` / `/report` / `/report.html` / `/report.md` | Status and reports |
| POST | `/api/analyses/{id}/fixes/{fix_id}` | `{decision: approved \| rejected}` (only verified fixes can be approved) |
| GET | `/api/analyses/{id}/patch?scope=approved\|verified` | Download a unified diff to apply yourself |
| POST | `/api/feedback` | Mark a finding as confirmed or a false positive (feeds learning) |
| GET | `/api/learning`, `/api/audit`, `/api/health` | Learning statistics, audit trail, status |

Set `SENTINEL_API_TOKEN` to require an `X-API-Key` or `Authorization: Bearer` header.

## Project layout

```
sentinelqa/         platform package (pipeline, engines, API, dashboard in web/)
demo_project/       deliberately defective codebase + KNOWN_DEFECTS.md answer key
tests/              52 platform tests (unit, end-to-end pipeline, API, LLM path with a fake provider)
benchmarks/         answer key, reference solution, held-out tests and scorer for demo_project
docs/               ARCHITECTURE.md, SECURITY.md, TEST_RESULTS.md, demo_results/
sandbox/Dockerfile  runner image for isolated execution
```

## Limitations (stated honestly)

- It analyses **Python** projects only. The architecture is per-language in parser, rules and test
  runner, so other languages can be added.
- Mutation-based repair can **overfit** to the tests. A patch that passes every test is not proof it
  is correct. That is why fixes need human approval and are delivered as patches, never applied
  automatically.
- Property tests check generic contracts: determinism, no mutation of inputs, no crash on boundary
  inputs. Some may flag behaviour that was intended, for example `restock` updating a dict in place.
  Use ✗ feedback to teach the system.
- The **local** sandbox is for development. It isolates the network only where user namespaces are
  available. Use the Docker backend (`SENTINEL_ALLOW_LOCAL_SANDBOX=false`) for untrusted code.
- The Docker backend is implemented but was not exercised in the environment where this release was
  tested, because no Docker daemon was available. The local backend and all 52 platform tests pass.
