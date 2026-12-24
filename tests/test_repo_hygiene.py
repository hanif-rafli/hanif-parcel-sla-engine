"""Repository hygiene tests for course codes, local paths, and tracked secrets."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from parcel_sla.config import REPO_ROOT

SKIP_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "data",
}

TEXT_SUFFIXES = {
    ".py",
    ".sql",
    ".md",
    ".toml",
    ".yml",
    ".yaml",
    ".txt",
    ".json",
    ".example",
    ".sh",
    ".ps1",
}

# Non-literal regexes avoid embedding searchable course codes or local paths in tests
COURSE_CODE_RE = re.compile(r"\bFIT\d{4}\b", re.IGNORECASE)
LOCAL_USER_PATH_RE = re.compile(r"(?:[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9._-]+/)")


def _iter_repo_text_files() -> list[Path]:
    files: list[Path] = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(REPO_ROOT).parts
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in rel_parts):
            continue
        if path.name == ".env":
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name in {".gitignore", ".env.example"}:
            files.append(path)
    return sorted(files)


def test_no_university_course_codes_in_public_repo() -> None:
    """Public code, SQL, and docs must cite Taniar & Rahayu (2021) directly, never unit codes."""
    offenders: list[str] = []
    for path in _iter_repo_text_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if COURSE_CODE_RE.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line_no}: {line.strip()}")
    assert not offenders, "Found course-code references in public repo:\n" + "\n".join(offenders)


def test_no_hardcoded_local_user_paths_in_public_repo() -> None:
    """Public repository files must never embed machine-specific home directory paths."""
    offenders: list[str] = []
    for path in _iter_repo_text_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if LOCAL_USER_PATH_RE.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line_no}: {line.strip()}")
    assert not offenders, "Found hardcoded local paths in public repo:\n" + "\n".join(offenders)


def test_secrets_and_raw_data_not_tracked_in_git() -> None:
    """Ensure `.env` and `data/raw/` CSVs are never tracked by git."""
    if not (REPO_ROOT / ".git").exists():
        return
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    tracked = proc.stdout.splitlines()
    forbidden = [f for f in tracked if f == ".env" or f.startswith("data/raw/")]
    assert not forbidden, f"Forbidden files tracked in git: {forbidden}"
