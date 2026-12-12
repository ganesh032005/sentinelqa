import zipfile

import pytest

from sentinelqa.ingestion import IngestionError, clone_repo, extract_zip


def test_zip_slip_rejected(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../escape.py", "print('x')")
    with pytest.raises(IngestionError):
        extract_zip(z, tmp_path / "out")


def test_zip_extracts_sources_only(tmp_path):
    z = tmp_path / "ok.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("proj/a.py", "x = 1")
        zf.writestr("proj/bin.exe", "MZ")
        zf.writestr("proj/.git/config", "[core]")
    root = extract_zip(z, tmp_path / "out")
    assert (root / "a.py").exists() and not (root / "bin.exe").exists()


@pytest.mark.parametrize("url", ["git@github.com:a/b.git", "https://evil.example.com/a/b", "file:///etc", "https://github.com/a/b;rm"])
def test_clone_rejects_bad_urls(tmp_path, url):
    with pytest.raises(IngestionError):
        clone_repo(url, tmp_path / "x")
