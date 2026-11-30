"""Build dist/applyguard_submission.zip for Brightspace, leaving out secrets, local state and caches.

The repo is often zipped by hand; .gitignore does not apply to a ZIP, so the exclusions are enforced here.
"""

from __future__ import annotations

import fnmatch
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist" / "applyguard_submission.zip"

EXCLUDE_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "runs", "logs", "dist", ".idea", ".vscode"}
EXCLUDE_FILES = [
    ".env",
    ".env.*",  # .env.example is re-allowed below
    "*.db",
    "*.sqlite",
    "*.sqlite-wal",
    "*.sqlite-shm",
    "*.db-wal",
    "*.db-shm",
    ".DS_Store",
    "*.pyc",
    "*.mp4",
]
EXCLUDE_PATHS = {"profile/profile.yaml", ".claude/settings.local.json"}
ALLOW = {".env.example"}
EXCLUDE_PREFIXES = ("profile/uploads/",)


def wanted(rel: str) -> bool:
    parts = rel.split("/")
    if any(p in EXCLUDE_DIRS for p in parts[:-1]):
        return False
    name = parts[-1]
    if name in ALLOW:
        return True
    if rel in EXCLUDE_PATHS or rel.startswith(EXCLUDE_PREFIXES):
        return False
    return not any(fnmatch.fnmatch(name, pat) for pat in EXCLUDE_FILES)


def main() -> int:
    OUT.parent.mkdir(exist_ok=True)
    files = sorted(p for p in ROOT.rglob("*") if p.is_file() and wanted(p.relative_to(ROOT).as_posix()))
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, Path("applyguard") / p.relative_to(ROOT))
    names = [p.relative_to(ROOT).as_posix() for p in files]
    leaked = [n for n in names if n == ".env" or n.endswith((".db", ".sqlite")) or n == "profile/profile.yaml"]
    if leaked:
        print("refusing: secret/state files would be included:", leaked)
        OUT.unlink()
        return 1
    missing = [n for n in ("README.md", "docs/EVAL_REPORT.md", "docs/ApplyGuard_Technical_Presentation.pptx", "evals/adversarial/adversarial_logs.json") if n not in names]
    print(f"wrote {OUT.relative_to(ROOT)}: {len(files)} files, {OUT.stat().st_size / 1e6:.1f} MB")
    if missing:
        print("WARNING missing deliverables:", missing)
    if "PROCESS_LOG.md" not in names:
        print("WARNING: PROCESS_LOG.md is missing (−10 points). Write it yourself, 200–300 words, then re-run `make dist`.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
