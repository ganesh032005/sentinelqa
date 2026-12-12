"""REST API + dashboard host."""
from __future__ import annotations

import hmac
import json
import logging
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import settings
from .ingestion import IngestionError, clone_repo, extract_zip
from .learning import KnowledgeBase
from .llm import get_provider
from .pipeline import run_pipeline
from .repair import compose_fixes, unified_diff
from .report import to_html, to_markdown, write_reports
from .sandbox import ExecutionPermit, docker_available, get_sandbox, isolation_report
from .storage import Store

log = logging.getLogger("sentinelqa.api")
settings.ensure_dirs()
store = Store(settings.data_dir / "sentinel.db")
executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="analysis")
WEB = Path(__file__).parent / "web"

app = FastAPI(title="SentinelQA", version=__version__,
              description="AI-powered static analysis, test generation, sandboxed execution and verified repair.")
app.add_middleware(CORSMiddleware, allow_origins=[], allow_methods=["*"], allow_headers=["*"])


# --------------------------------------------------------------------------------------------- auth
def actor(authorization: str | None = Header(default=None), x_api_key: str | None = Header(default=None),
          x_user: str | None = Header(default=None)) -> str:
    if settings.api_token:
        supplied = x_api_key or (authorization[7:] if authorization and authorization.startswith("Bearer ") else "")
        if not supplied or not hmac.compare_digest(supplied, settings.api_token):
            raise HTTPException(401, "Invalid or missing API token")
    return (x_user or "api-user")[:64]


def require_exec_permission(x_exec_token: str | None = Header(default=None),
                            x_api_key: str | None = Header(default=None)) -> None:
    """In public demo mode, only holders of SENTINEL_EXEC_TOKEN may run code in the sandbox."""
    if settings.exec_token:
        supplied = x_exec_token or x_api_key or ""
        if not hmac.compare_digest(supplied, settings.exec_token):
            raise HTTPException(403, "Sandboxed execution is restricted on this server (execution token required)")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


# --------------------------------------------------------------------------------------------- models
class GitSource(BaseModel):
    url: str = Field(..., examples=["https://github.com/owner/repo"])
    ref: str | None = None
    name: str | None = None


class AnalysisRequest(BaseModel):
    llm_provider: Literal["auto", "anthropic", "openai", "ollama", "offline"] = "auto"
    allow_execution: bool = Field(False, description="Explicit approval to run tests in the sandbox")
    repair: bool = True


class FixDecision(BaseModel):
    decision: Literal["approved", "rejected"]


class Feedback(BaseModel):
    analysis_id: str | None = None
    fingerprint: str | None = None
    rule_id: str
    verdict: Literal["confirmed", "false_positive"]


# --------------------------------------------------------------------------------------------- jobs
def _run_job(aid: str) -> None:
    a = store.get_analysis(aid)
    if not a:
        return
    p = store.get_project(a["project_id"])
    out = Path(a["out_dir"])

    def progress(stage: str, pct: float) -> None:
        store.update_analysis(aid, stage=stage, progress=round(pct, 3))

    store.update_analysis(aid, status="running")
    try:
        provider = get_provider(a["llm_provider"])
        permit = ExecutionPermit(project_id=p["id"], approved_by=a["approved_by"] or "?") \
            if a["execution_approved"] else None
        sandbox = get_sandbox() if permit else None
        result = run_pipeline(Path(p["root_path"]), out, provider=provider, permit=permit, sandbox=sandbox,
                              repair=bool(a["repair"]), progress=progress)
        write_reports(result, out, p["name"])
        q0, q1 = result["quality_before"], result.get("quality_after")
        store.update_analysis(aid, status="completed" if permit else "awaiting_permission", stage="done", progress=1.0,
                              quality_before=q0["overall"], grade_before=q0["grade"],
                              quality_after=q1["overall"] if q1 else None, grade_after=q1["grade"] if q1 else None,
                              finished_at=time.time())
        store.audit("system", "analysis.finished", {"analysis": aid, "score": q0["overall"],
                                                    "executed": bool(permit)})
    except Exception as e:  # report, never crash the worker
        log.exception("analysis %s failed", aid)
        store.update_analysis(aid, status="failed", error=str(e)[:2000], finished_at=time.time())
        store.audit("system", "analysis.failed", {"analysis": aid, "error": str(e)[:300]})


def _load_result(a: dict[str, Any]) -> dict[str, Any]:
    path = Path(a["out_dir"]) / "report.json"
    if not path.exists():
        raise HTTPException(409, f"Report not ready (status: {a['status']})")
    r = json.loads(path.read_text())
    decisions = store.fix_decisions(a["id"])
    if r.get("execution") and r["execution"].get("fixes"):
        for f in r["execution"]["fixes"]:
            f["decision"] = decisions.get(f["fix_id"])
    fb = store.feedback_for(a["id"])
    for f in r.get("findings", []):
        f["feedback"] = fb.get(f["fingerprint"])
    return r


def _analysis_or_404(aid: str) -> dict[str, Any]:
    a = store.get_analysis(aid)
    if not a:
        raise HTTPException(404, "analysis not found")
    return a


# --------------------------------------------------------------------------------------------- routes
@app.get("/api/health")
def health() -> dict[str, Any]:
    prov = get_provider()
    return {"status": "ok", "version": __version__, "llm_provider": prov.name, "llm_model": prov.model,
            "docker_sandbox": docker_available(), "sandbox": isolation_report(get_sandbox()),
            "auth_required": bool(settings.api_token), "execution_restricted": bool(settings.exec_token)}


@app.post("/api/projects/upload", status_code=201)
async def upload_project(file: UploadFile = File(...), name: str | None = Form(None),
                         who: str = Depends(actor)) -> dict[str, Any]:
    if not (file.filename or "").lower().endswith(".zip"):
        raise HTTPException(400, "Upload a .zip archive of the project")
    limit = settings.max_upload_mb * 1024 * 1024
    tmp = Path(tempfile.mkstemp(suffix=".zip")[1])
    size = 0
    try:
        with tmp.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"Upload exceeds {settings.max_upload_mb} MB")
                out.write(chunk)
        dest = settings.data_dir / "projects" / f"up_{int(time.time() * 1000)}"
        try:
            root = extract_zip(tmp, dest)
        except IngestionError as e:
            shutil.rmtree(dest, ignore_errors=True)
            raise HTTPException(400, str(e)) from e
    finally:
        tmp.unlink(missing_ok=True)
    proj = store.create_project(name or Path(file.filename or "project").stem, "upload", file.filename, root)
    store.audit(who, "project.uploaded", {"project": proj["id"], "bytes": size})
    return proj


@app.post("/api/projects/git", status_code=201)
def git_project(src: GitSource, who: str = Depends(actor)) -> dict[str, Any]:
    dest = settings.data_dir / "projects" / f"git_{int(time.time() * 1000)}"
    try:
        root = clone_repo(src.url, dest, src.ref)
    except IngestionError as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(400, str(e)) from e
    proj = store.create_project(src.name or src.url.rstrip("/").split("/")[-1].removesuffix(".git"), "git",
                                f"{src.url}@{src.ref or 'default'}", root)
    store.audit(who, "project.cloned", {"project": proj["id"], "url": src.url})
    return proj


@app.get("/api/projects")
def list_projects(_: str = Depends(actor)) -> list[dict[str, Any]]:
    return store.list_projects()


@app.post("/api/projects/{pid}/analyses", status_code=202)
def start_analysis(pid: str, req: AnalysisRequest, who: str = Depends(actor),
                   x_exec_token: str | None = Header(default=None),
                   x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    if req.allow_execution:
        require_exec_permission(x_exec_token, x_api_key)
    if not store.get_project(pid):
        raise HTTPException(404, "project not found")
    a = store.create_analysis(pid, req.llm_provider, req.allow_execution, who if req.allow_execution else None,
                              req.repair, settings.data_dir / "reports")
    store.audit(who, "analysis.requested", {"analysis": a["id"], "execution_approved": req.allow_execution})
    executor.submit(_run_job, a["id"])
    return a


@app.post("/api/analyses/{aid}/approve-execution", status_code=202)
def approve_execution(aid: str, who: str = Depends(actor),
                      _perm: None = Depends(require_exec_permission)) -> dict[str, Any]:
    """Human approval gate: re-runs the analysis with permission to execute tests in the sandbox."""
    a = _analysis_or_404(aid)
    if a["status"] in ("queued", "running"):
        raise HTTPException(409, "analysis still running")
    store.update_analysis(aid, execution_approved=1, approved_by=who, status="queued", stage="queued", progress=0,
                          error=None)
    store.audit(who, "execution.approved", {"analysis": aid})
    executor.submit(_run_job, aid)
    return store.get_analysis(aid)  # type: ignore[return-value]


@app.get("/api/analyses")
def list_analyses(project_id: str | None = None, _: str = Depends(actor)) -> list[dict[str, Any]]:
    return store.list_analyses(project_id)


@app.get("/api/analyses/{aid}")
def get_analysis(aid: str, _: str = Depends(actor)) -> dict[str, Any]:
    return _analysis_or_404(aid)


@app.get("/api/analyses/{aid}/report")
def get_report(aid: str, _: str = Depends(actor)) -> JSONResponse:
    a = _analysis_or_404(aid)
    return JSONResponse(_load_result(a))


@app.get("/api/analyses/{aid}/report.md", response_class=PlainTextResponse)
def get_report_md(aid: str, _: str = Depends(actor)) -> str:
    a = _analysis_or_404(aid)
    p = store.get_project(a["project_id"])
    return to_markdown(_load_result(a), p["name"] if p else aid)


@app.get("/api/analyses/{aid}/report.html", response_class=HTMLResponse)
def get_report_html(aid: str, _: str = Depends(actor)) -> str:
    a = _analysis_or_404(aid)
    p = store.get_project(a["project_id"])
    return to_html(_load_result(a), p["name"] if p else aid)


@app.post("/api/analyses/{aid}/fixes/{fix_id}")
def decide_fix(aid: str, fix_id: str, body: FixDecision, who: str = Depends(actor)) -> dict[str, Any]:
    a = _analysis_or_404(aid)
    r = _load_result(a)
    fixes = {f["fix_id"]: f for f in (r.get("execution") or {}).get("fixes", [])}
    if fix_id not in fixes:
        raise HTTPException(404, "fix not found")
    if body.decision == "approved" and fixes[fix_id]["verified"] is not True:
        raise HTTPException(409, "Only sandbox-verified fixes can be approved")
    store.decide_fix(aid, fix_id, body.decision, who)
    store.audit(who, f"fix.{body.decision}", {"analysis": aid, "fix": fix_id, "file": fixes[fix_id]["file"]})
    return {"fix_id": fix_id, "decision": body.decision}


@app.get("/api/analyses/{aid}/patch", response_class=PlainTextResponse)
def download_patch(aid: str, scope: Literal["approved", "verified"] = "approved", _: str = Depends(actor)) -> str:
    """Unified diff the developer applies themselves. The platform never writes to the original code."""
    a = _analysis_or_404(aid)
    r = _load_result(a)
    ex = r.get("execution") or {}
    fixes = ex.get("fixes", [])
    if scope == "verified":
        p = Path(a["out_dir"]) / "verified_fixes.patch"
        return p.read_text() if p.exists() else ""
    chosen = [f for f in fixes if f.get("decision") == "approved"]
    proj = store.get_project(a["project_id"])
    root = Path(proj["root_path"])  # the original upload; read-only from the platform's point of view
    by_file: dict[str, list[dict]] = {}
    for f in chosen:
        by_file.setdefault(f["file"], []).append(f)
    out = []
    for rel, fs in sorted(by_file.items()):
        original = (root / rel).read_text(errors="replace")
        patched, conflicts = compose_fixes(original, fs)
        if conflicts:
            out.append(f"# WARNING: could not apply fixes {', '.join(conflicts)} to {rel} independently\n")
        out.append(unified_diff(rel, original, patched))
    return "".join(out)


@app.post("/api/feedback")
def feedback(body: Feedback, who: str = Depends(actor)) -> dict[str, Any]:
    kb = KnowledgeBase()
    precision = kb.feedback(body.rule_id, body.verdict)
    store.add_feedback(body.analysis_id, body.fingerprint, body.rule_id, body.verdict, who)
    store.audit(who, "finding.feedback", body.model_dump())
    return {"rule_id": body.rule_id, **precision, "suppressed": kb.is_suppressed(body.rule_id)}


@app.get("/api/learning")
def learning(_: str = Depends(actor)) -> dict[str, Any]:
    return KnowledgeBase().stats()


@app.get("/api/audit")
def audit(limit: int = 200, _: str = Depends(actor)) -> list[dict[str, Any]]:
    return store.audit_entries(min(limit, 1000))


@app.on_event("startup")
def seed_demo_project() -> None:
    """Optionally load the bundled defective demo project so a fresh deployment has something to show."""
    if not settings.seed_demo or store.list_projects():
        return
    candidates = [Path(__file__).resolve().parents[1] / "demo_project", Path.cwd() / "demo_project"]
    demo = next((d for d in candidates if d.is_dir()), None)
    if demo is None:
        return
    dest = settings.data_dir / "projects" / "demo_shopcart"
    shutil.copytree(demo, dest, dirs_exist_ok=True)
    p = store.create_project("shopcart (demo, deliberately defective)", "bundled", "demo_project", dest)
    a = store.create_analysis(p["id"], "auto", False, None, True, settings.data_dir / "reports")
    store.audit("system", "demo.seeded", {"project": p["id"]})
    executor.submit(_run_job, a["id"])


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")
