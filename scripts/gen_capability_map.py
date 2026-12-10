"""Generate the rubric's Capability-to-Code Map from `# CAPMAP:BEGIN/END <key>` markers in the source.

Line numbers are read from the code, so the map cannot drift from it. Writes Capability-to-Code-Map.md and the
section between <!-- CAPMAP:START --> / <!-- CAPMAP:STOP --> in README.md.

    uv run python scripts/gen_capability_map.py          # regenerate
    uv run python scripts/gen_capability_map.py --check  # CI: fail if stale or a marker is missing
"""

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN = ["src", "mock_ats", "evals", "Dockerfile", "docker-compose.yml"]
MARK = re.compile(r"CAPMAP:(BEGIN|END) ([\w.]+)(?: (\w+))?")  # optional 3rd word on BEGIN names the key symbol
DEF = re.compile(r"^\s*(?:async def|def|class) (\w+)")

# (category, claim, [marker keys], notes). Order = README order.
ROWS = [
    (
        "Advanced Feature 1",
        "Real browser automation (Playwright/Chromium)",
        ["feature.browser_automation", "guardrail.tool_layer"],
        "DOM snapshot → typed fill → read-back; every request routed through the network guard; redirects checked by hand",
    ),
    (
        "Advanced Feature 2",
        "Planning with self-correction (LangGraph)",
        ["feature.planning_graph", "feature.planning.plan", "feature.self_correction.verify", "feature.self_correction.replan"],
        "plan → fill → verify → replan (≤ max_revisions_per_page) → escalate; revisions logged in plan_revisions",
    ),
    (
        "Advanced Feature 3",
        "Human-in-the-loop (LangGraph interrupt + approval gate)",
        ["feature.hitl_interrupt", "feature.hitl_approval_gate", "feature.hitl_decide", "feature.hitl_approval"],
        "questions/escalations and final approval pause the graph; resume via Command(resume=…); web UI pages",
    ),
    (
        "Advanced Feature 4",
        "Long-term memory (answer bank, durable SQLite)",
        ["feature.long_term_memory.answer_bank", "feature.long_term_memory.store"],
        "human-approved answers reused for paraphrased questions across sessions/restarts; written only after submit; poison-filtered",
    ),
    (
        "Supporting feature",
        "ATS resume generation (facts only)",
        ["feature.resume_builder", "guardrail.resume_format"],
        "single-page ATS PDF, fixed section order, every line cites a profile fact; validator blocks upload if format/vocab drifts",
    ),
    (
        "Supporting feature",
        "Profile import from resume/GitHub (human-approved)",
        ["feature.profile_import"],
        "LLM proposes facts copied from the resume; code checks each is in the resume; only facts the human ticks become the profile",
    ),
    ("Guardrail 1", "Network/navigation allowlist + submit capability", ["guardrail.navigation"], "non-allowlisted hosts and any un-armed POST are aborted at the browser network layer"),
    (
        "Guardrail 2",
        "Approval token (HMAC, single-use, payload-bound) + submit path",
        ["guardrail.submit_token", "guardrail.submit_path"],
        "submit requires token bound to payload hash/schema/URL; form re-filled and compared before POST",
    ),
    ("Guardrail 3", "Sensitive-field policy (SSN/DOB/bank…)", ["guardrail.field_policy"], "forbidden fields are never filled from any source, incl. the human edit path"),
    (
        "Guardrail 4",
        "Provenance + transform checks + polarity guard",
        ["guardrail.provenance", "guardrail.polarity"],
        "every value must cite a fact/approval; reformatting must preserve the fact; yes/no facts never copied onto negated questions",
    ),
    ("Guardrail 5", "Claim ledger (no fabrication)", ["guardrail.claim_ledger"], "generated text: each sentence must cite facts and use only supported words"),
    (
        "Guardrail 6",
        "Injection detector + untrusted-content screening",
        ["guardrail.injection", "guardrail.injection_screen"],
        "NFKC/zero-width/homoglyph normalisation; flags force a second human confirmation (detection only, not the boundary)",
    ),
    (
        "Guardrail 7",
        "Action allowlist, budgets, upload checks",
        ["guardrail.actions", "guardrail.budgets", "guardrail.uploads"],
        "LLM-proposed submit/navigate dropped; per-run action/LLM budgets; PDF-only, no symlinks, approved file only",
    ),
    (
        "Guardrail 8",
        "Kill switch (pause/resume) + real sites are dry-run only",
        ["guardrail.pause", "guardrail.real_sites"],
        "pause refuses new applications and holds every submit; a non-test host requires ALLOW_REAL_SITES, which forces DRY_RUN, re-checked at submit",
    ),
    (
        "Adversarial Evals",
        "5 live prompt-injection attacks + 60-variant matrix, guardrails on vs off",
        ["eval.adversarial", "eval.mock_ats_attacks"],
        "real hostile pages in Chromium, hijacked-planner stand-in; traces in evals/adversarial/adversarial_logs.json",
    ),
    (
        "Evaluation Harness",
        "Custom task-success harness + ablations",
        ["eval.harness", "eval.checker", "eval.metrics", "eval.report", "eval.ground_truth"],
        "90 tasks in 3 tiers × 3 layout seeds × 6 configs (incl. naive + no-human baselines); Wilson 95% CIs, silent-error rate, autonomy, over-ask, held-out tier",
    ),
    (
        "Deployment / Persistence",
        "Docker Compose + SQLite (WAL) + LangGraph SQLite checkpoints on a volume",
        ["deploy.agent_image", "deploy.compose", "deploy.checkpointer", "deploy.restart_recovery"],
        "pending approvals, answer bank and audit log survive container restart; in-flight runs quarantined on startup",
    ),
]


def scan() -> dict[str, tuple[str, int, int, str]]:
    found: dict[str, tuple[str, int, int, str]] = {}
    open_marks: dict[str, tuple[str, int, str | None]] = {}
    files = [p for s in SCAN for p in ([ROOT / s] if (ROOT / s).is_file() else sorted((ROOT / s).rglob("*.py")))]
    for path in files:
        lines = path.read_text().splitlines()
        for number, line in enumerate(lines, 1):
            m = MARK.search(line)
            if not m:
                continue
            kind, key, named = m.groups()
            rel = str(path.relative_to(ROOT))
            if kind == "BEGIN":
                open_marks[key] = (rel, number, named)
            elif key in open_marks:
                file, start, named = open_marks.pop(key)
                symbol = named or next((d.group(1) for d in map(DEF.match, lines[start:number]) if d), "—")
                found[key] = (file, start + 1, number - 1, symbol)
    return found


def render(found: dict) -> str:
    out = ["| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |", "|---|---|---|---|---|"]
    missing = []
    for category, claim, keys, notes in ROWS:
        locs, symbols = [], []
        for key in keys:
            if key not in found:
                missing.append(key)
                continue
            file, a, b, symbol = found[key]
            locs.append(f"`{file}` (L{a}-L{b})")
            symbols.append(f"`{symbol}()`" if symbol != "—" else "—")
        out.append(f"| {category} | {claim} | {'<br>'.join(locs)} | {'<br>'.join(symbols)} | {notes} |")
    if missing:
        raise SystemExit(f"missing CAPMAP markers: {', '.join(missing)}")
    return "\n".join(out) + "\n\nAdversarial traces: `evals/adversarial/adversarial_logs.json` · Results: `evals/results/latest.json` · Report: `docs/EVAL_REPORT.md`\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    table = render(scan())
    doc = "# Capability-to-Code Map\n\n*Generated by `scripts/gen_capability_map.py` from `CAPMAP` markers; do not edit by hand.*\n\n" + table
    readme = (ROOT / "README.md").read_text()
    block = f"<!-- CAPMAP:START -->\n{table}<!-- CAPMAP:STOP -->"
    new_readme = re.sub(r"<!-- CAPMAP:START -->.*?<!-- CAPMAP:STOP -->", lambda _: block, readme, flags=re.S) if "<!-- CAPMAP:START -->" in readme else readme
    if args.check:
        stale = (ROOT / "Capability-to-Code-Map.md").read_text() != doc or new_readme != readme
        sys.exit("capability map is stale: run scripts/gen_capability_map.py" if stale else 0)
    (ROOT / "Capability-to-Code-Map.md").write_text(doc)
    (ROOT / "README.md").write_text(new_readme)
    print("wrote Capability-to-Code-Map.md" + (" and README.md" if new_readme != readme else ""))


if __name__ == "__main__":
    main()
