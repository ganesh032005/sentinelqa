"""SQLite persistence: projects, analyses, fix decisions, feedback and an append-only audit log."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, source_type TEXT NOT NULL, source_ref TEXT,
    root_path TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS analyses (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), status TEXT NOT NULL,
    stage TEXT, progress REAL DEFAULT 0, llm_provider TEXT, execution_approved INTEGER DEFAULT 0,
    approved_by TEXT, repair INTEGER DEFAULT 1, error TEXT, out_dir TEXT, quality_before REAL,
    quality_after REAL, grade_before TEXT, grade_after TEXT, created_at REAL NOT NULL, finished_at REAL
);
CREATE TABLE IF NOT EXISTS fix_decisions (
    analysis_id TEXT NOT NULL, fix_id TEXT NOT NULL, decision TEXT NOT NULL, decided_by TEXT,
    decided_at REAL NOT NULL, PRIMARY KEY (analysis_id, fix_id)
);
CREATE TABLE IF NOT EXISTS finding_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, analysis_id TEXT, fingerprint TEXT, rule_id TEXT NOT NULL,
    verdict TEXT NOT NULL, actor TEXT, at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT, action TEXT NOT NULL, detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_analyses_project ON analyses(project_id);
"""


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.c = c
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise

    # ------------------------------------------------------------------ projects
    def create_project(self, name: str, source_type: str, source_ref: str | None, root: Path) -> dict[str, Any]:
        pid = uuid.uuid4().hex[:12]
        with self.conn() as c:
            c.execute("INSERT INTO projects VALUES (?,?,?,?,?,?)",
                      (pid, name, source_type, source_ref, str(root), time.time()))
        return self.get_project(pid)  # type: ignore[return-value]

    def get_project(self, pid: str) -> dict[str, Any] | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        return dict(r) if r else None

    def list_projects(self) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute("""SELECT p.*, (SELECT COUNT(*) FROM analyses a WHERE a.project_id=p.id) AS analyses,
                   (SELECT a.id FROM analyses a WHERE a.project_id=p.id ORDER BY created_at DESC LIMIT 1) AS latest
                   FROM projects p ORDER BY created_at DESC""").fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ analyses
    def create_analysis(self, project_id: str, llm: str, approved: bool, approved_by: str | None,
                        repair: bool, out_dir: Path) -> dict[str, Any]:
        aid = uuid.uuid4().hex[:12]
        with self.conn() as c:
            c.execute("""INSERT INTO analyses (id, project_id, status, stage, progress, llm_provider,
                         execution_approved, approved_by, repair, out_dir, created_at)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                      (aid, project_id, "queued", "queued", 0.0, llm, int(approved), approved_by, int(repair),
                       str(out_dir / aid), time.time()))
        return self.get_analysis(aid)  # type: ignore[return-value]

    def update_analysis(self, aid: str, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE analyses SET {cols} WHERE id=?", (*fields.values(), aid))

    def get_analysis(self, aid: str) -> dict[str, Any] | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM analyses WHERE id=?", (aid,)).fetchone()
        return dict(r) if r else None

    def list_analyses(self, project_id: str | None = None) -> list[dict[str, Any]]:
        q, args = "SELECT * FROM analyses", ()
        if project_id:
            q, args = q + " WHERE project_id=?", (project_id,)
        with self.conn() as c:
            return [dict(r) for r in c.execute(q + " ORDER BY created_at DESC", args).fetchall()]

    # ------------------------------------------------------------------ decisions & feedback
    def decide_fix(self, aid: str, fix_id: str, decision: str, actor: str) -> None:
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO fix_decisions VALUES (?,?,?,?,?)",
                      (aid, fix_id, decision, actor, time.time()))

    def fix_decisions(self, aid: str) -> dict[str, str]:
        with self.conn() as c:
            return {r["fix_id"]: r["decision"] for r in
                    c.execute("SELECT fix_id, decision FROM fix_decisions WHERE analysis_id=?", (aid,))}

    def add_feedback(self, aid: str | None, fingerprint: str | None, rule_id: str, verdict: str, actor: str) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO finding_feedback (analysis_id, fingerprint, rule_id, verdict, actor, at) "
                      "VALUES (?,?,?,?,?,?)", (aid, fingerprint, rule_id, verdict, actor, time.time()))

    def feedback_for(self, aid: str) -> dict[str, str]:
        with self.conn() as c:
            return {r["fingerprint"]: r["verdict"] for r in c.execute(
                "SELECT fingerprint, verdict FROM finding_feedback WHERE analysis_id=? ORDER BY at", (aid,))}

    # ------------------------------------------------------------------ audit
    def audit(self, actor: str, action: str, detail: dict[str, Any] | None = None) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO audit_log (at, actor, action, detail) VALUES (?,?,?,?)",
                      (time.time(), actor, action, json.dumps(detail or {})))

    def audit_entries(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) | {"detail": json.loads(r["detail"] or "{}")} for r in rows]
