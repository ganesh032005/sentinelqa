"""End-to-end analysis pipeline.

Phase 1 (no code execution): parse -> static analysis -> metrics/duplication -> LLM review -> test generation
Phase 2 (requires ExecutionPermit): baseline test run -> failure analysis -> repair search ->
                                    verification re-run -> before/after quality report
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .failures import analyze_failures
from .learning import KnowledgeBase
from .llm import LLMProvider, OfflineProvider
from .llm.prompts import PROMPT_VERSION
from .metrics import detect_duplication, function_findings, module_metrics
from .models import Category, Finding, Severity
from .parser import parse_project
from .repair import RepairEngine
from .review import dedupe, review_functions
from .sandbox import BaseSandbox, ExecutionPermit, get_sandbox, isolation_report
from .scoring import quality_score
from .static_analysis import analyze_module
from .testgen import GEN_DIR, generate_tests, write_suite

log = logging.getLogger("sentinelqa.pipeline")
Progress = Callable[[str, float], None]

# Benchmark answer keys. Left out of the working copy so that neither the LLM nor the tests it writes can read them.
ANSWER_KEYS = ("KNOWN_DEFECTS.md",)


def _noop(stage: str, pct: float) -> None:
    log.info("[%3.0f%%] %s", pct * 100, stage)


def static_phase(root: Path, provider: LLMProvider) -> dict[str, Any]:
    project = parse_project(root)
    modules = project["modules"]
    findings: list[Finding] = []
    for m in modules:
        src = (root / m.path).read_text(errors="replace")
        findings += analyze_module(m, project["trees"].get(m.path), src)
        if not m.is_test:
            for fn in m.functions:
                findings += function_findings(fn)
    dup_findings, dup_stats = detect_duplication(modules, project["trees"], root)
    findings += dup_findings
    metrics = module_metrics(modules, root)
    functions = [f for m in modules if not m.is_test for f in m.functions]
    llm_findings = review_functions(provider, functions, findings)
    findings = dedupe(findings + llm_findings)
    return {"project": project, "findings": findings, "metrics": metrics, "duplication": dup_stats}


def run_pipeline(source_root: Path, out_dir: Path, *, provider: LLMProvider | None = None,
                 permit: ExecutionPermit | None = None, sandbox: BaseSandbox | None = None,
                 repair: bool = True, progress: Progress = _noop,
                 kb: KnowledgeBase | None = None) -> dict[str, Any]:
    """Analyse a project. `source_root` is never written to."""
    t0 = time.time()
    kb = kb or KnowledgeBase()
    provider = provider or OfflineProvider()
    provider.reset_stats()
    out_dir.mkdir(parents=True, exist_ok=True)
    shadow = out_dir / "shadow"
    if shadow.exists():
        shutil.rmtree(shadow)
    shutil.copytree(source_root, shadow, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", *ANSWER_KEYS))

    progress("Parsing source & building dependency graph", 0.05)
    st = static_phase(shadow, provider)
    project, findings = st["project"], st["findings"]
    modules = project["modules"]
    progress("Generating unit tests", 0.3)
    suite = generate_tests(modules, provider)
    written = write_suite(suite, shadow)

    result: dict[str, Any] = {
        "meta": {"tool": "SentinelQA", "version": __version__, "prompt_version": PROMPT_VERSION,
                 "llm_provider": provider.name, "llm_model": provider.model, "started_at": t0},
        "summary": {
            "files": len(modules), "source_files": sum(1 for m in modules if not m.is_test),
            "test_files": sum(1 for m in modules if m.is_test),
            "functions": sum(len(m.functions) for m in modules if not m.is_test),
            "sloc": st["metrics"]["total_sloc"],
        },
        "dependencies": {
            "graph": project["dependency_graph"], "external": project["external_dependencies"],
            "declared": project["declared_requirements"], "undeclared": project["undeclared_dependencies"],
            "cycles": project["import_cycles"],
        },
        "metrics": st["metrics"], "duplication": st["duplication"],
        "findings": [f.to_dict() for f in findings],
        "generated_tests": {"count": suite.count, "engines": suite.engines, "files": written,
                            "by_symbol": suite.tests_by_symbol,
                            "code": {k: v for k, v in suite.files.items() if k.endswith(".py") and v}},
        "execution": None,
    }
    for cyc in project["import_cycles"]:
        findings.append(Finding("SQA030", "Circular import", " -> ".join(cyc), cyc[0].replace(".", "/") + ".py", 1,
                                Severity.MEDIUM, Category.MAINTAINABILITY,
                                recommendation="Break the cycle by moving shared code to a lower-level module."))
    for dep in project["undeclared_dependencies"]:
        findings.append(Finding("SQA031", "Undeclared dependency", f"`{dep}` is imported but not declared in "
                                "requirements/pyproject.", "requirements.txt", 1, Severity.LOW, Category.MAINTAINABILITY,
                                recommendation=f"Add `{dep}` to your dependency manifest."))
    result["findings"] = [kb.adjust(f.to_dict()) for f in findings]
    mi = st["metrics"]["avg_maintainability_index"]
    sloc_src = sum(p["sloc"] for p in st["metrics"]["modules"] if not p["is_test"])
    result["quality_before"] = quality_score(findings, sloc_src, mi, None, st["duplication"]["duplication_pct"])

    if permit is None:
        result["execution"] = {"status": "awaiting_permission",
                               "note": "Tests were generated but not executed. Approve execution to run them in the sandbox."}
        result["llm"] = _finish_llm(provider, out_dir)
        progress("Static analysis complete (execution not approved)", 1.0)
        result["meta"]["duration_s"] = round(time.time() - t0, 2)
        return result

    # ------------------------------------------------------------------ phase 2: execution
    sandbox = sandbox or get_sandbox()
    progress("Running test suite in sandbox (baseline)", 0.4)
    baseline = sandbox.run(shadow, permit, label="baseline")
    progress("Analysing failed tests", 0.55)
    failures = analyze_failures(baseline.cases, modules, findings, suite.tests_by_symbol, shadow, provider)
    test_findings = _test_failure_findings(failures)

    suggestions = []
    sandbox_runs = 1
    if repair:
        progress("Searching for verified fixes", 0.6)
        engine = RepairEngine(shadow, sandbox, permit, provider, baseline, modules, findings, failures, kb)
        suggestions = engine.run()
        sandbox_runs += engine.sandbox_runs

    # verification: apply every verified fix to a separate copy and re-run everything with coverage
    progress("Re-running tests with verified fixes applied", 0.85)
    verified_dir = out_dir / "verified"
    if verified_dir.exists():
        shutil.rmtree(verified_dir)
    shutil.copytree(shadow, verified_dir)
    applied = []
    for s in suggestions:
        if s.verified:
            (verified_dir / s.file).write_text(s.patched)  # patched = full file text after this fix (cumulative)
            applied.append(s.fix_id)
    after = sandbox.run(verified_dir, permit, label="after-fixes") if applied else baseline
    sandbox_runs += 1 if applied else 0
    st_after = static_phase(verified_dir, OfflineProvider())
    after_failures = analyze_failures(after.cases, st_after["project"]["modules"], st_after["findings"],
                                      suite.tests_by_symbol, verified_dir, None) if applied else failures
    after_findings = st_after["findings"] + _test_failure_findings(after_failures)
    sloc_after = sum(p["sloc"] for p in st_after["metrics"]["modules"] if not p["is_test"])

    before_fps = {(f["rule_id"], f["file"], f["symbol"]) for f in result["findings"] if f["source"] == "static"}
    after_fps = {(f.rule_id, f.file, f.symbol) for f in st_after["findings"]}
    resolved = sorted(before_fps - after_fps)

    result["findings"] = [kb.adjust(f.to_dict()) for f in findings + test_findings]
    result["quality_before"] = quality_score(findings + test_findings, sloc_src, mi, baseline,
                                             st["duplication"]["duplication_pct"])
    result["quality_after"] = quality_score(after_findings, sloc_after, st_after["metrics"]["avg_maintainability_index"],
                                            after, st_after["duplication"]["duplication_pct"])
    result["execution"] = {
        "status": "completed", "isolation": isolation_report(sandbox), "approved_by": permit.approved_by,
        "baseline": baseline.to_dict(), "after": after.to_dict(), "sandbox_runs": sandbox_runs,
        "failure_analysis": [fa.to_dict() for fa in failures],
        "fixes": [s.to_dict() for s in suggestions], "fixes_applied_in_verification": applied,
        "resolved_static_findings": [{"rule_id": r, "file": f, "symbol": s} for r, f, s in resolved],
        "remaining_failures": [c.nodeid for c in after.cases if c.outcome in ("failed", "error")],
    }
    patch = "".join(_combined_patch(shadow, verified_dir, [s.file for s in suggestions if s.verified]))
    (out_dir / "verified_fixes.patch").write_text(patch)
    result["execution"]["patch_file"] = "verified_fixes.patch"
    result["llm"] = _finish_llm(provider, out_dir)
    result["meta"]["duration_s"] = round(time.time() - t0, 2)
    kb.log_run({"at": t0, "failing_before": len(failures), "fixes_verified": len(applied),
                "remaining": len(result["execution"]["remaining_failures"]), "sandbox_runs": sandbox_runs})
    kb.save()
    result["learning"] = kb.stats()
    progress("Done", 1.0)
    return result


def _finish_llm(provider: LLMProvider, out_dir: Path) -> dict[str, Any]:
    """Write every prompt and reply to llm_trace.jsonl and return the call counts for the report."""
    trace = out_dir / "llm_trace.jsonl"
    trace.unlink(missing_ok=True)
    if provider.stats.calls:
        trace.write_text("".join(json.dumps(c) + "\n" for c in provider.stats.calls))
    return provider.stats.summary()


def _test_failure_findings(failures) -> list[Finding]:
    """One finding per faulty function (not per failing test) so scores are not dominated by test counts."""
    grouped: dict[tuple, list] = {}
    for fa in failures:
        grouped.setdefault((fa.file or fa.test_file, fa.symbol), []).append(fa)
    out = []
    for (file, symbol), fas in grouped.items():
        excs = sorted({fa.exception for fa in fas})
        best = max(fas, key=lambda x: x.confidence)
        out.append(Finding(
            "TST001", f"{len(fas)} failing test(s) in {symbol or file}", best.explanation, file or "?",
            best.line or 1, Severity.HIGH, Category.TEST_FAILURE, source="test", symbol=symbol,
            recommendation=best.root_cause, confidence=best.confidence,
            snippet="\n".join(fa.test for fa in fas[:10]) + (f"\n... (+{len(fas) - 10})" if len(fas) > 10 else "")
            + f"\nexceptions: {', '.join(excs)}"))
    return out


def _combined_patch(before_root: Path, after_root: Path, files: list[str]):
    from .repair import unified_diff
    for rel in sorted(set(files)):
        if rel.startswith(GEN_DIR):
            continue
        yield unified_diff(rel, (before_root / rel).read_text(), (after_root / rel).read_text())
