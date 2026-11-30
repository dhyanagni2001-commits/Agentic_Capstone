import sys

from applyguard.config import get_settings
from applyguard.memory.facts import load_profile


def main() -> int:
    settings = get_settings()
    checks = {"configuration": True, "profile": bool(load_profile(settings.profile_path).facts), "guardrails": settings.guardrails == "on"}
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'} {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
