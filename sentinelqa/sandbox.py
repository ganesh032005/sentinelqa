"""Isolated test execution.

Two backends:
  * DockerSandbox - preferred. No network, read-only root FS, dropped capabilities, memory/CPU/PID limits,
                    non-root user, throw-away container.
  * LocalSandbox  - fallback for development/CI. Fresh temp copy, scrubbed environment, POSIX resource
                    limits (CPU, memory, file size, open files), own process group, hard timeout and,
                    when the kernel allows it, a private network namespace (`unshare -n`).

Nothing is ever executed unless the caller passes an explicit ExecutionPermit.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .config import settings
from .models import TestCaseResult, TestRunResult

log = logging.getLogger("sentinelqa.sandbox")


class ExecutionNotPermitted(PermissionError):
    pass


@dataclass(frozen=True)
class ExecutionPermit:
    """Proof that a human (or an explicit CLI flag) approved running this project's code."""
    project_id: str
    approved_by: str
    reason: str = "user approval"


# ------------------------------------------------------------------------------------------ parsing
def parse_junit(xml_path: Path) -> list[TestCaseResult]:
    if not xml_path.exists():
        return []
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError:
        return []
    cases: list[TestCaseResult] = []
    for tc in root.iter("testcase"):
        cls = tc.get("classname", "")
        name = tc.get("name", "")
        file = cls.replace(".", "/") + ".py" if cls else ""
        # classname is "pkg.module" or "pkg.module.TestClass"
        outcome, message, tb = "passed", None, None
        for tag in ("failure", "error", "skipped"):
            el = tc.find(tag)
            if el is not None:
                outcome = {"failure": "failed", "error": "error", "skipped": "skipped"}[tag]
                message = (el.get("message") or "")[:2000]
                tb = (el.text or "")[-6000:]
                break
        cases.append(TestCaseResult(nodeid=f"{cls}::{name}", file=file, name=name, outcome=outcome,
                                    duration=float(tc.get("time", 0) or 0), message=message, traceback=tb))
    return cases


def parse_coverage(json_path: Path) -> dict:
    if not json_path.exists():
        return {}
    data = json.loads(json_path.read_text())
    files = {}
    for f, info in data.get("files", {}).items():
        s = info.get("summary", {})
        files[f] = {"percent": round(s.get("percent_covered", 0.0), 1),
                    "statements": s.get("num_statements", 0), "missing": s.get("missing_lines", 0),
                    "missing_lines": info.get("missing_lines", [])[:200],
                    "branches": s.get("num_branches", 0), "partial_branches": s.get("num_partial_branches", 0)}
    t = data.get("totals", {})
    return {"percent": round(t.get("percent_covered", 0.0), 1), "statements": t.get("num_statements", 0),
            "covered": t.get("covered_lines", 0), "branches": t.get("num_branches", 0),
            "covered_branches": t.get("covered_branches", 0), "files": files}


# ------------------------------------------------------------------------------------------ backends
COVERAGE_OMIT = "*/tests/*,*/test_*.py,*_test.py,*/conftest.py,*/sentinel_generated_tests/*,*/setup.py"


def _pytest_args(targets: list[str] | None) -> list[str]:
    return ["-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=.sentinel_junit.xml",
            "-o", "junit_family=xunit1", "--tb=short", "--maxfail=500", *(targets or [])]


@lru_cache(maxsize=1)
def _can_unshare_net() -> bool:
    exe = shutil.which("unshare")
    if not exe or not sys.platform.startswith("linux"):
        return False
    try:
        return subprocess.run([exe, "-rn", "true"], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


@lru_cache(maxsize=1)
def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(["docker", "image", "inspect", settings.sandbox_image], capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


class BaseSandbox:
    name = "base"

    def run(self, workspace: Path, permit: ExecutionPermit, label: str = "run",
            targets: list[str] | None = None, coverage: bool = True, timeout: int | None = None) -> TestRunResult:
        if not isinstance(permit, ExecutionPermit):
            raise ExecutionNotPermitted("Test execution requires an explicit ExecutionPermit")
        timeout = timeout or settings.test_timeout_s
        run_dir = Path(tempfile.mkdtemp(prefix="sentinel_run_"))
        try:
            shutil.copytree(workspace, run_dir / "proj", dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".coverage*"))
            proj = run_dir / "proj"
            t0 = time.time()
            exit_code, out, timed_out = self._execute(proj, targets, coverage, timeout)
            result = TestRunResult(run_id=uuid.uuid4().hex[:10], label=label, sandbox=self.name,
                                   duration=round(time.time() - t0, 2), timed_out=timed_out, exit_code=exit_code,
                                   stdout_tail=out[-4000:])
            result.cases = parse_junit(proj / ".sentinel_junit.xml")
            counter = {"passed": "passed", "failed": "failed", "error": "errors", "skipped": "skipped"}
            for c in result.cases:
                attr = counter[c.outcome]
                setattr(result, attr, getattr(result, attr) + 1)
            if coverage:
                result.coverage = parse_coverage(proj / ".sentinel_cov.json")
                # make paths relative to the project root
                files = result.coverage.get("files", {})
                result.coverage["files"] = {k.split("proj/", 1)[-1] if "proj/" in k else k: v for k, v in files.items()}
            if not result.cases and exit_code not in (0, 5):
                result.errors = 1
                result.cases = [TestCaseResult(nodeid="<collection>", file="", name="collection",
                                               outcome="error", message="Test collection/execution failed",
                                               traceback=out[-4000:])]
            return result
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)

    def _execute(self, proj: Path, targets: list[str] | None, coverage: bool, timeout: int) -> tuple[int, str, bool]:
        raise NotImplementedError


class LocalSandbox(BaseSandbox):
    name = "local"

    def _limits(self) -> None:  # runs in the child before exec
        import resource
        os.setsid()
        mem = settings.sandbox_memory_mb * 1024 * 1024
        for res, val in ((resource.RLIMIT_AS, mem), (resource.RLIMIT_FSIZE, 50 * 1024 * 1024),
                         (resource.RLIMIT_NOFILE, 512), (resource.RLIMIT_CPU, settings.test_timeout_s + 5),
                         (resource.RLIMIT_CORE, 0)):
            try:
                resource.setrlimit(res, (val, val))
            except (ValueError, OSError):
                pass

    def _env(self, proj: Path) -> dict[str, str]:
        pp = [str(proj)] + ([str(proj / "src")] if (proj / "src").is_dir() else [])
        return {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(proj), "PYTHONPATH": os.pathsep.join(pp),
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "LANG": "C.UTF-8",
                "NO_PROXY": "*", "no_proxy": "*"}  # secrets / API keys are intentionally NOT inherited

    def _cmd(self, args: list[str]) -> list[str]:
        cmd = [sys.executable] + args
        if _can_unshare_net():
            cmd = ["unshare", "-rn"] + cmd
        return cmd

    def _execute(self, proj: Path, targets: list[str] | None, coverage: bool, timeout: int) -> tuple[int, str, bool]:
        env = self._env(proj)
        if coverage:
            args = ["-m", "coverage", "run", "--branch", f"--source={proj}", f"--omit={COVERAGE_OMIT}",
                    "--data-file=.sentinel_cov"] + _pytest_args(targets)
        else:
            args = _pytest_args(targets)
        timed_out = False
        proc = subprocess.Popen(self._cmd(args), cwd=proj, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, preexec_fn=self._limits)
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            out, _ = proc.communicate()
        text = out.decode(errors="replace")
        if coverage and not timed_out:
            subprocess.run(self._cmd(["-m", "coverage", "json", "--data-file=.sentinel_cov",
                                      "-o", ".sentinel_cov.json", "-q"]),
                           cwd=proj, env=env, capture_output=True, timeout=60, preexec_fn=self._limits)
        return proc.returncode if proc.returncode is not None else -9, text, timed_out


class DockerSandbox(BaseSandbox):
    name = "docker"

    def _execute(self, proj: Path, targets: list[str] | None, coverage: bool, timeout: int) -> tuple[int, str, bool]:
        os.chmod(proj, 0o777)
        for p in proj.rglob("*"):
            os.chmod(p, 0o777 if p.is_dir() else 0o666)
        pytest_cmd = " ".join(["python"] + _pytest_args(targets))
        if coverage:
            inner = (f"python -m coverage run --branch --source=/work --omit='{COVERAGE_OMIT}' "
                     f"--data-file=.sentinel_cov {pytest_cmd[len('python '):]}; rc=$?; "
                     "python -m coverage json --data-file=.sentinel_cov -o .sentinel_cov.json -q; exit $rc")
        else:
            inner = pytest_cmd
        name = f"sentinel-{uuid.uuid4().hex[:8]}"
        cmd = ["docker", "run", "--rm", "--name", name, "--network", "none",
               "--memory", f"{settings.sandbox_memory_mb}m", "--cpus", str(settings.sandbox_cpus),
               "--pids-limit", "256", "--read-only", "--tmpfs", "/tmp:rw,size=64m",
               "--security-opt", "no-new-privileges", "--cap-drop", "ALL", "--user", "65534:65534",
               "-e", "PYTHONPATH=/work:/work/src", "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
               "-v", f"{proj}:/work:rw", "-w", "/work", settings.sandbox_image, "sh", "-c", inner]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout + 30)
            return r.returncode, (r.stdout + r.stderr).decode(errors="replace"), False
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "kill", name], capture_output=True)
            return -9, "timeout", True


def get_sandbox(mode: str | None = None) -> BaseSandbox:
    mode = (mode or settings.sandbox_mode).lower()
    if mode == "docker" or (mode == "auto" and docker_available()):
        if docker_available():
            return DockerSandbox()
        if mode == "docker":
            raise RuntimeError(f"Docker sandbox requested but image {settings.sandbox_image} is unavailable")
    if not settings.allow_local_sandbox:
        raise ExecutionNotPermitted("Local sandbox disabled (SENTINEL_ALLOW_LOCAL_SANDBOX=false) and Docker unavailable")
    return LocalSandbox()


def isolation_report(sb: BaseSandbox) -> dict:
    if isinstance(sb, DockerSandbox):
        return {"backend": "docker", "network": "none", "filesystem": "read-only root + scratch mount",
                "limits": f"{settings.sandbox_memory_mb}MB RAM, {settings.sandbox_cpus} CPU, 256 PIDs",
                "user": "nobody (65534)", "capabilities": "all dropped"}
    return {"backend": "local", "network": "isolated (netns)" if _can_unshare_net() else "NOT isolated (no netns)",
            "filesystem": "temporary copy, deleted after run",
            "limits": f"{settings.sandbox_memory_mb}MB address space, CPU {settings.test_timeout_s}s, 50MB files",
            "environment": "scrubbed (no API keys/secrets)", "timeout_s": settings.test_timeout_s}
