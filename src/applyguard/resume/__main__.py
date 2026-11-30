"""`python -m applyguard.resume [profile.yaml] [out_dir]`: build and validate the ATS resume."""

import sys
from pathlib import Path

from applyguard.memory.facts import load_profile
from applyguard.resume.builder import build_resume
from applyguard.resume.validate import check_resume, extract_text_lines


def main() -> int:
    profile_path = Path(sys.argv[1] if len(sys.argv) > 1 else "profile/profile.example.yaml")
    out_dir = Path(sys.argv[2] if len(sys.argv) > 2 else "runs/resume")
    profile = load_profile(profile_path)
    path = build_resume(profile, out_dir)
    decision = check_resume(path, profile)
    print("\n".join(extract_text_lines(path.read_bytes())))
    print(f"\n{path}: {'PASS' if decision.allowed else 'FAIL'} - {decision.reason}")
    return 0 if decision.allowed else 1


if __name__ == "__main__":
    sys.exit(main())
