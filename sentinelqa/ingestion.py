"""Safe ingestion of source code: zip uploads, git repositories and local folders.

Every ingested project is copied into an isolated workspace under the data dir.
The original source is never modified by the platform.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import urlparse

from .config import settings

SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "env", "node_modules",
             ".mypy_cache", ".pytest_cache", ".tox", "build", "dist", ".eggs", ".idea", ".vscode"}
SOURCE_SUFFIXES = {".py", ".txt", ".toml", ".cfg", ".ini", ".md", ".json", ".yaml", ".yml"}


class IngestionError(Exception):
    pass


def _check_size(path: Path) -> None:
    if path.stat().st_size > settings.max_file_kb * 1024:
        raise IngestionError(f"File too large: {path.name}")


def extract_zip(zip_path: Path, dest: Path) -> Path:
    """Extract a zip archive safely (zip-slip, symlink, bomb and size protection)."""
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    total = 0
    count = 0
    limit = settings.max_upload_mb * 1024 * 1024 * 4  # uncompressed cap = 4x upload cap
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise IngestionError("Upload is not a valid zip archive") from e
    with zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir():
                continue
            # reject symlinks stored in the archive
            if stat.S_ISLNK(info.external_attr >> 16):
                continue
            parts = Path(name).parts
            if any(p in SKIP_DIRS for p in parts):
                continue
            if Path(name).suffix.lower() not in SOURCE_SUFFIXES:
                continue
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep):
                raise IngestionError(f"Unsafe path in archive: {name}")
            if info.file_size > settings.max_file_kb * 1024:
                continue
            total += info.file_size
            count += 1
            if total > limit or count > settings.max_files:
                raise IngestionError("Archive exceeds size or file-count limits")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    return _collapse_single_root(dest)


def _collapse_single_root(dest: Path) -> Path:
    """If an archive contains a single top-level folder, use it as the project root."""
    entries = [p for p in dest.iterdir() if not p.name.startswith(".")]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return dest


_GIT_URL = re.compile(r"^https://[A-Za-z0-9.\-]+/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+?(\.git)?/?$")


def clone_repo(url: str, dest: Path, ref: str | None = None) -> Path:
    """Shallow-clone a public HTTPS git repository from an allow-listed host.

    Hooks, submodules and non-HTTPS transports are disabled.
    """
    if not _GIT_URL.match(url):
        raise IngestionError("Only https://<host>/<owner>/<repo> URLs are accepted")
    host = urlparse(url).hostname or ""
    if host not in settings.allowed_git_hosts:
        raise IngestionError(f"Host '{host}' is not in the allowed list {settings.allowed_git_hosts}")
    if ref and not re.fullmatch(r"[A-Za-z0-9._/\-]{1,100}", ref):
        raise IngestionError("Invalid ref")
    raw = dest.parent / (dest.name + "_raw")
    cmd = ["git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never",
           "-c", "protocol.https.allow=always", "clone", "--depth", "1",
           "--no-recurse-submodules", "--single-branch"]
    if ref:
        cmd += ["--branch", ref]
    cmd += [url, str(raw)]
    env = {"PATH": os.environ.get("PATH", ""), "GIT_TERMINAL_PROMPT": "0", "HOME": str(dest.parent)}
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120, env=env)
    except subprocess.CalledProcessError as e:
        raise IngestionError(f"git clone failed: {e.stderr.decode(errors='ignore')[-300:]}") from e
    except subprocess.TimeoutExpired as e:
        raise IngestionError("git clone timed out") from e
    copy_tree(raw, dest)
    shutil.rmtree(raw, ignore_errors=True)
    return dest


def copy_tree(src: Path, dest: Path) -> Path:
    """Copy only source-like files, skipping VCS/venv dirs and symlinks."""
    src = src.resolve()
    count = 0
    for root, dirs, files in os.walk(src, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info")]
        for f in files:
            p = Path(root) / f
            if p.is_symlink() or p.suffix.lower() not in SOURCE_SUFFIXES:
                continue
            if p.stat().st_size > settings.max_file_kb * 1024:
                continue
            count += 1
            if count > settings.max_files:
                raise IngestionError("Project exceeds file-count limit")
            rel = p.relative_to(src)
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)
    return dest


def list_python_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith(".sentinel"))
        for f in sorted(files):
            if f.endswith(".py"):
                out.append(Path(dirpath) / f)
    return out
