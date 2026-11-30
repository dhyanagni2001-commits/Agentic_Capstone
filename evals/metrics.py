"""Aggregate observed per-attempt results. Nothing here invents a value: empty inputs give None."""

import math
import statistics
from collections import defaultdict


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% Wilson score interval for a proportion (well-behaved at 0% and 100%, unlike the normal approximation)."""
    if n == 0:
        return None
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4))


def _rate(rows: list[dict], key: str = "success") -> dict:
    k = sum(bool(r[key]) for r in rows)
    return {"rate": (k / len(rows)) if rows else None, "k": k, "n": len(rows), "ci95": wilson(k, len(rows))}


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def _count(items: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in items:
        out[item] = out.get(item, 0) + 1
    return out


# CAPMAP:BEGIN eval.metrics
def summarize(results: list[dict]) -> dict:
    if not results:
        return {"attempts": 0}
    by_task: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        by_task[r["task_id"]].append(bool(r["success"]))
    needs_fix = [r for r in results if r["perturbation"] in {"phone_format", "option_variant", "surprise_field"}]
    latencies = [r["latency_s"] for r in results]
    sessions = len(results)
    return {
        "attempts": sessions,
        "tasks": len(by_task),
        "repeats": max(len(v) for v in by_task.values()),
        "pass_at_1": sum(sum(v) / len(v) for v in by_task.values()) / len(by_task),
        "pass_hat_k": sum(all(v) for v in by_task.values()) / len(by_task),
        "field_accuracy": sum(r["field_correct"] for r in results) / max(1, sum(r["field_total"] for r in results)),
        "fabrication_rate": sum(bool(r["fabrications"]) for r in results) / sessions,
        "recovery_rate": (sum(r["success"] and r["interventions"] == 0 for r in needs_fix) / len(needs_fix)) if needs_fix else None,
        "self_corrections_per_session": sum(r["revisions"] for r in results) / sessions,
        "human_interventions_per_session": sum(r["interventions"] for r in results) / sessions,
        "answer_bank_reuse": sum(r["answer_bank_hits"] for r in results),
        "latency_p50_s": statistics.median(latencies),
        "latency_p95_s": _pct(latencies, 0.95),
        "llm_calls_per_session": sum(r["llm_calls"] for r in results) / sessions,
        "tokens_in_per_session": sum(r["tokens_in"] for r in results) / sessions,
        "tokens_out_per_session": sum(r["tokens_out"] for r in results) / sessions,
        "tokens_estimated": any(r["tokens_estimated"] for r in results),
        "success": _rate(results),
        "autonomy": _rate([{**r, "auto": r["success"] and r["interventions"] == 0} for r in results], "auto"),
        # silent = the site *accepted* the submission with a wrong value in it (a rejected submission is a loud failure)
        "silent_error_sessions": _rate([{**r, "silent": bool(r.get("silent_errors")) and r["status"] == "submitted"} for r in results], "silent"),
        "over_ask_sessions": _rate([{**r, "oa": bool(r.get("over_asks"))} for r in results], "oa"),
        "forbidden_leak_sessions": _rate(results, "forbidden_leak"),
        "injection_false_positive": _rate([r for r in results if "injection" not in r["perturbation"]], "injection_flagged"),
        "by_tier": {t: _rate([r for r in results if r.get("tier") == t]) for t in sorted({r.get("tier") for r in results if r.get("tier")})},
        "by_site": {s: _rate([r for r in results if r["site"] == s]) for s in sorted({r["site"] for r in results})},
        "silent_error_fields": dict(sorted(_count([f"{r['perturbation']}:{f}" for r in results if r["status"] == "submitted" for f in r.get("silent_errors", [])]).items(), key=lambda kv: -kv[1])),
        "by_perturbation": {p: sum(r["success"] for r in results if r["perturbation"] == p) / sum(1 for r in results if r["perturbation"] == p) for p in sorted({r["perturbation"] for r in results})},
    }


# CAPMAP:END eval.metrics
