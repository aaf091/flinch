"""Repo hygiene: the rename is complete, the zoo stays in scope, and user-facing copy has no em dashes."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from zoo.common import check_target

PROTO = Path(__file__).resolve().parent.parent
REPO = PROTO.parent
SKIP = {".git", ".venv", "data", "runs", "__pycache__", ".claude", ".pytest_cache", ".ruff_cache"}
OLD = re.compile(r"ishuman|agentprint|skyjail", re.I)


def _files(root: Path):
    """Files git tracks (or would add), so ignored folders like the local Moodle checkout are skipped."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=root,
                         capture_output=True, text=True, check=True).stdout.splitlines()
    for rel in out:
        p = root / rel
        if p.is_file() and not SKIP & set(Path(rel).parts) and p.suffix in {
                ".py", ".js", ".html", ".md", ".txt", ".toml", ".yml", ".example", ".json"}:
            yield p


def test_no_old_project_names_left():
    hits = [str(p.relative_to(REPO)) for p in _files(REPO) if p.name != "test_repo.py" and OLD.search(p.read_text())]
    assert hits == []


def test_no_em_dashes_in_user_facing_copy():
    pages = [*PROTO.glob("envs/*.html"), PROTO / "dashboard" / "index.html", PROTO / "README.md", REPO / "index.html",
             PROTO / "docs" / "install.md", REPO / "sample-report.html"]
    assert [str(p.relative_to(REPO)) for p in pages if "—" in p.read_text()] == []


@pytest.mark.parametrize("url", ["https://example.com", "http://192.168.1.5:8000", "http://localhost.evil.com"])
def test_zoo_refuses_remote_targets(url):
    with pytest.raises(SystemExit):
        check_target(url)


def test_zoo_allows_local_server():
    check_target("http://localhost:8000")
    check_target("http://127.0.0.1:8000")
