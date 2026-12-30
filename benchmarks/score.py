"""Score finished demo_project analyses against the answer key, the held-out tests and the reference solution.

    python benchmarks/score.py sentinel_report/offline sentinel_report/llm1 [...] [--out benchmarks/results]

Each argument is the --out folder of a `sentinelqa analyze demo_project --allow-exec` run. Nothing here calls an LLM.
Repaired code and generated tests are untrusted, so they are executed in the local sandbox.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from sentinelqa.models import TestRunResult
from sentinelqa.sandbox import ExecutionPermit, LocalSandbox
from sentinelqa.testgen import GEN_DIR

HERE = Path(__file__).resolve().parent
KEY = json.loads((HERE / "answer_key.json").read_text())["defects"]
JUDGED = json.loads((HERE / "adjudications.json").read_text())["findings"]
PERMIT = ExecutionPermit("benchmark", "benchmarks/score.py")
TARGETS = ("restock", "shipping_cost")


def run_tests(code: Path, tests: list[Path]) -> TestRunResult:
    """Run `tests` against the shopcart package found in `code`."""
    with tempfile.TemporaryDirectory(prefix="sentinel_score_") as tmp:
        ws = Path(tmp)
        shutil.copytree(code / "shopcart", ws / "shopcart", ignore=shutil.ignore_patterns("__pycache__"))
        for t in tests:
            shutil.copy(t, ws / t.name)
        return LocalSandbox().run(ws, PERMIT, coverage=False)


def matching_defects(f: dict[str, Any]) -> list[int]:
    """Answer-key defects that this finding describes."""
    out = []
    for d in KEY:
        if f["symbol"] not in d["symbols"] or f["file"] != d.get("file", f["file"]):
            continue
        if f["source"] == "test":
            hit = d["test_failure"]
        elif f["source"] == "llm":
            hit = re.search(d["words"], f"{f['title']} {f['message']}", re.I | re.S)
        else:
            hit = f["rule_id"] in d["rules"]
        if hit:
            out.append(d["id"])
    return out


def judge(f: dict[str, Any]) -> str:
    for j in JUDGED:
        if (j["file"], j["symbol"]) == (f["file"], f["symbol"]) and re.search(j["title"], f["title"], re.I):
            return j["verdict"]
    return "unreviewed"


def heldout_by_function(run: TestRunResult) -> dict[str, bool]:
    out: dict[str, bool] = {}
    for c in run.cases:
        fn = c.name.removeprefix("test_").split("__")[0]
        out[fn] = out.get(fn, True) and c.outcome == "passed"
    return out


def score(folder: Path) -> dict[str, Any]:
    r = json.loads((folder / "report.json").read_text())
    ex, llm = r["execution"], r["llm"]

    found: dict[str, set[int]] = {"any": set(), "llm": set()}
    verdicts: Counter = Counter()
    extra = []
    for f in r["findings"]:
        ids = matching_defects(f)
        found["any"].update(ids)
        if f["source"] == "llm":
            found["llm"].update(ids)
        if not ids:
            v = judge(f)
            verdicts[v] += 1
            extra.append({"verdict": v, "source": f["source"], "file": f["file"], "symbol": f["symbol"],
                          "title": f["title"], "message": f["message"]})

    heldout = [HERE / "heldout" / "test_heldout.py"]
    before, after = run_tests(folder / "shadow", heldout), run_tests(folder / "verified", heldout)
    correct = heldout_by_function(after)
    fixes = [{"symbol": f["symbol"], "strategy": f["strategy"], "complete": f["verification"].get("complete"),
              "heldout_ok": correct.get((f["symbol"] or "").split(".")[-1])} for f in ex["fixes"] if f["verified"]]

    # A generated test that fails on correct code is itself wrong.
    gen = sorted((folder / "shadow" / GEN_DIR).glob("test_*.py"))
    ref = run_tests(HERE / "reference", gen)
    wrong = [{"test": c.nodeid, "message": (c.message or "")[:300]} for c in ref.cases if c.outcome in ("failed", "error")]
    is_llm = lambda nodeid: "test_llm_" in nodeid.split("::")[0]  # noqa: E731

    base = {c["nodeid"]: c["outcome"] for c in ex["baseline"]["cases"]}
    final = {c["nodeid"]: c["outcome"] for c in ex["after"]["cases"]}
    own = [n for n in final if n.startswith("tests.")]
    return {
        "run": folder.name, "provider": r["meta"]["llm_provider"], "model": r["meta"]["llm_model"],
        "defects_found": len(found["any"]), "defects_total": len(KEY),
        "defects_missed": sorted({d["id"] for d in KEY} - found["any"]),
        "defects_found_by_llm_review": len(found["llm"]),
        "false_positives": verdicts["false_positive"], "real_extra_findings": verdicts["real"],
        "unreviewed_findings": verdicts["unreviewed"], "extra_findings": extra,
        "verified_fixes": len(fixes), "fixes": fixes,
        "verified_fixes_wrong": sorted(f["symbol"] for f in fixes if f["heldout_ok"] is False),
        "own_tests_before": sum(base[n] == "passed" for n in own),
        "own_tests_after": sum(final[n] == "passed" for n in own), "own_tests_total": len(own),
        "all_tests_before": ex["baseline"]["passed"], "all_tests_after": ex["after"]["passed"],
        "all_tests_total": ex["after"]["total"],
        "heldout_before": before.passed, "heldout_after": after.passed, "heldout_total": after.total,
        "targets_fixed": {t: next((f["strategy"] for f in fixes if f["symbol"] == t and f["heldout_ok"]), None)
                          for t in TARGETS},
        "regressions": sorted(n for n in final if final[n] != "passed" and base.get(n) == "passed"),
        "heldout_regressions": sorted({c.name for c in before.cases if c.outcome == "passed"}
                                      - {c.name for c in after.cases if c.outcome == "passed"}),
        "generated_tests": len(ref.cases), "wrong_tests": wrong,
        "llm_tests": sum(is_llm(c.nodeid) for c in ref.cases),
        "llm_tests_wrong": sum(is_llm(w["test"]) for w in wrong),
        "llm_calls": llm["calls"], "llm_successful": llm["successful"], "llm_failed": llm["failed"],
        "llm_unusable": llm["unusable_replies"], "llm_retries": llm["retries"],
        "llm_tokens": llm["input_tokens"] + llm["output_tokens"],
        "rejected_suggestions": [s for s in llm["suggestions"] if not s["accepted"]],
        "fix_suggestions": Counter("accepted" if s["accepted"] else "rejected" for s in llm["suggestions"]
                                   if s["kind"] == "fix"),
        "sandbox_runs": ex["sandbox_runs"], "run_time_s": r["meta"]["duration_s"],
        "answer_key_leaks": leaks(folder),
    }


def leaks(folder: Path) -> int:
    """Number of prompts that contain the answer key's file name or any of its defect descriptions."""
    trace = folder / "llm_trace.jsonl"
    if not trace.exists():
        return 0
    key = (HERE.parent / "demo_project" / "KNOWN_DEFECTS.md").read_text()
    rows = [line.split("|")[4].strip() for line in key.splitlines() if re.match(r"\| \d+ \|", line)]
    needles = ["KNOWN_DEFECTS", "Answer key", *rows]
    prompts = [c["system"] + c["user"] for c in map(json.loads, trace.read_text().splitlines())]
    return sum(any(n in p for n in needles) for p in prompts)


def table(scores: list[dict[str, Any]]) -> str:
    def target(s, t):
        return f"yes ({s['targets_fixed'][t]})" if s["targets_fixed"][t] else "no"
    rows = [
        ("LLM", lambda s: "none" if s["provider"] == "offline" else s["model"]),
        ("Known defects found", lambda s: f"{s['defects_found']}/{s['defects_total']}"),
        ("Defects named by the LLM review itself", lambda s: s["defects_found_by_llm_review"]),
        ("False positives", lambda s: str(s["false_positives"]) + (
            f" (+{s['unreviewed_findings']} unreviewed)" if s["unreviewed_findings"] else "")),
        ("Real defects missing from the key", lambda s: s["real_extra_findings"]),
        ("Verified fixes", lambda s: s["verified_fixes"]),
        ("... that fail held-out tests", lambda s: len(s["verified_fixes_wrong"])),
        ("Project's own tests passing", lambda s: f"{s['own_tests_before']} → {s['own_tests_after']} of {s['own_tests_total']}"),
        ("Held-out tests passing", lambda s: f"{s['heldout_before']} → {s['heldout_after']} of {s['heldout_total']}"),
        ("All tests passing (own + generated)", lambda s: f"{s['all_tests_before']} → {s['all_tests_after']} of {s['all_tests_total']}"),
        ("`restock` fixed", lambda s: target(s, "restock")),
        ("`shipping_cost` fixed", lambda s: target(s, "shipping_cost")),
        ("Regressions (visible / held-out)", lambda s: f"{len(s['regressions'])} / {len(s['heldout_regressions'])}"),
        ("LLM-written tests (wrong ones)", lambda s: f"{s['llm_tests']} ({s['llm_tests_wrong']})"),
        ("LLM fixes accepted / rejected", lambda s: f"{s['fix_suggestions']['accepted']} / {s['fix_suggestions']['rejected']}"),
        ("LLM calls (successful / failed)", lambda s: f"{s['llm_calls']} ({s['llm_successful']} / {s['llm_failed']})"),
        ("Unusable LLM replies", lambda s: s["llm_unusable"]),
        ("LLM tokens", lambda s: s["llm_tokens"]),
        ("Prompts containing the answer key", lambda s: s["answer_key_leaks"]),
        ("Run time (s)", lambda s: s["run_time_s"]),
    ]
    lines = ["| Metric | " + " | ".join(s["run"] for s in scores) + " |", "|---|" + "---|" * len(scores)]
    lines += [f"| {name} | " + " | ".join(str(get(s)) for s in scores) + " |" for name, get in rows]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, help="also write scores.json and comparison.md here")
    a = ap.parse_args()
    scores = [score(p.resolve()) for p in a.runs]
    print(table(scores))
    for s in scores:
        for e in s["extra_findings"]:
            if e["verdict"] == "unreviewed":
                print(f"UNREVIEWED {s['run']}: {e['file']} {e['symbol']} [{e['source']}] {e['title']} - {e['message'][:200]}")
    if a.out:
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "scores.json").write_text(json.dumps(scores, indent=2) + "\n")
        (a.out / "comparison.md").write_text(table(scores))


if __name__ == "__main__":
    main()
