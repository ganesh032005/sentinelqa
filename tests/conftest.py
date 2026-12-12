import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SENTINEL_LLM_PROVIDER", "offline")
os.environ.setdefault("SENTINEL_SANDBOX", "local")
os.environ.setdefault("SENTINEL_DATA_DIR", __import__("tempfile").mkdtemp(prefix="sqa_test_"))

import pytest  # noqa: E402

DEMO = ROOT / "demo_project"


@pytest.fixture
def demo_root() -> Path:
    return DEMO


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    from sentinelqa.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    settings.ensure_dirs()
