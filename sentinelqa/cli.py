"""Command-line interface: `sentinelqa analyze <path>` and `sentinelqa serve`."""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import sys
import tempfile
from pathlib import Path

from .config import settings
from .ingestion import clone_repo, copy_tree, extract_zip
from .llm import get_provider
from .pipeline import run_pipeline
from .report import write_reports
from .sandbox import ExecutionPermit, get_sandbox


def _load_source(target: str, work: Path) -> Path:
    if target.startswith("https://"):
        return clone_repo(target, work / "src")
    p = Path(target)
    if p.suffix == ".zip":
        return extract_zip(p, work / "src")
    if not p.is_dir():
        raise SystemExit(f"Not a directory, zip or https git URL: {target}")
    return copy_tree(p, work / "src")


def cmd_analyze(a: argparse.Namespace) -> int:
    out = Path(a.out).resolve()
    with tempfile.TemporaryDirectory(prefix="sentinel_cli_") as tmp:
        src = _load_source(a.target, Path(tmp))
        provider = get_provider(a.llm)
        if provider.name == "offline" and a.llm not in ("auto", "offline"):
            raise SystemExit(f"--llm {a.llm} was requested but it is not configured (missing key or unreachable host).")
        permit = ExecutionPermit(project_id=str(a.target), approved_by=f"cli:{getpass.getuser()}",
                                 reason="--allow-exec flag") if a.allow_exec else None
        sandbox = get_sandbox(a.sandbox) if permit else None
        result = run_pipeline(src, out, provider=provider, permit=permit, sandbox=sandbox, repair=not a.no_repair,
                              progress=lambda s, p: print(f"[{p*100:5.1f}%] {s}", file=sys.stderr))
    paths = write_reports(result, out, Path(a.target).name or a.target)
    q0, q1 = result["quality_before"], result.get("quality_after")
    llm = result["llm"]
    if llm["failed"]:
        print(f"WARNING: {llm['failed']} of {llm['calls']} LLM calls failed: {next(iter(llm['errors']))}", file=sys.stderr)
    print(json.dumps({"reports": paths, "llm_calls": {k: llm[k] for k in ("calls", "successful", "failed")}, "quality_before": q0["overall"], "grade_before": q0["grade"],
                      "quality_after": q1["overall"] if q1 else None, "grade_after": q1["grade"] if q1 else None,
                      "findings": len(result["findings"])}, indent=2))
    if a.fail_under is not None:
        score = (q1 or q0)["overall"]
        return 0 if score >= a.fail_under else 2
    return 0


def cmd_serve(a: argparse.Namespace) -> int:
    import uvicorn
    uvicorn.run("sentinelqa.api:app", host=a.host, port=a.port, log_level="info")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="sentinelqa", description="AI-powered software quality platform")
    sub = p.add_subparsers(dest="cmd", required=True)
    an = sub.add_parser("analyze", help="Analyse a folder, .zip or https git URL")
    an.add_argument("target")
    an.add_argument("--out", default="sentinel_report")
    an.add_argument("--allow-exec", action="store_true",
                    help="Permit running the project's tests (and generated tests) inside the sandbox")
    an.add_argument("--sandbox", default=settings.sandbox_mode, choices=["auto", "docker", "local"])
    an.add_argument("--llm", default=settings.llm_provider, choices=["auto", "anthropic", "openai", "ollama", "offline"])
    an.add_argument("--no-repair", action="store_true")
    an.add_argument("--fail-under", type=float, default=None, help="Exit 2 if quality score is below this (CI gate)")
    an.set_defaults(func=cmd_analyze)
    sv = sub.add_parser("serve", help="Start the API + dashboard")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.set_defaults(func=cmd_serve)
    a = p.parse_args(argv)
    settings.ensure_dirs()
    return a.func(a)


if __name__ == "__main__":
    raise SystemExit(main())
