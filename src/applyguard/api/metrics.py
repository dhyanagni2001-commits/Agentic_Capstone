"""ApplyGuard counters for /metrics, read from the database at scrape time.

No Prometheus server is deployed; the endpoint exists so the counters can be read and tested, and the dashboard
shows the same numbers. Reading from SQLite (not in-process counters) keeps them correct across restarts.
"""

from collections.abc import Iterator
from pathlib import Path

from prometheus_client import CollectorRegistry, GCCollector, PlatformCollector, ProcessCollector
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily
from prometheus_client.registry import Collector

from applyguard.memory.db import Database


class ApplyGuardCollector(Collector):
    def __init__(self, db: Database, kill_switch: Path):
        self.db, self.kill_switch = db, kill_switch

    def collect(self) -> Iterator[GaugeMetricFamily | CounterMetricFamily]:
        with self.db.connect() as connection:
            by_status = connection.execute("SELECT status,count(*) FROM applications GROUP BY status").fetchall()
            decisions = connection.execute("SELECT action,decision,count(*) FROM audit_log WHERE actor='guardrail' GROUP BY action,decision").fetchall()
            llm = connection.execute("SELECT provider,model,success,count(*),coalesce(sum(tokens_in),0),coalesce(sum(tokens_out),0) FROM llm_usage GROUP BY provider,model,success").fetchall()
            memory = connection.execute("SELECT count(*),coalesce(sum(uses),0) FROM answer_bank").fetchone()
            revisions = connection.execute("SELECT count(*) FROM plan_revisions").fetchone()[0]
            questions = connection.execute("SELECT count(*) FROM audit_log WHERE action='question' AND decision='pause'").fetchone()[0]

        applications = GaugeMetricFamily("applyguard_applications", "Applications by current status", labels=["status"])
        for status, count in by_status:
            applications.add_metric([status], count)
        yield applications

        guardrails = CounterMetricFamily("applyguard_guardrail_decisions", "Guardrail decisions by guardrail and outcome", labels=["guardrail", "decision"])
        for action, decision, count in decisions:
            guardrails.add_metric([action, decision], count)
        yield guardrails

        calls = CounterMetricFamily("applyguard_llm_calls", "LLM calls", labels=["provider", "model", "success"])
        tokens = CounterMetricFamily("applyguard_llm_tokens", "LLM tokens", labels=["provider", "model", "direction"])
        for provider, model, success, count, tokens_in, tokens_out in llm:
            calls.add_metric([provider, model, "true" if success else "false"], count)
            tokens.add_metric([provider, model, "in"], tokens_in)
            tokens.add_metric([provider, model, "out"], tokens_out)
        yield calls
        yield tokens

        yield GaugeMetricFamily("applyguard_answer_bank_entries", "Human-approved answers in long-term memory", value=memory[0])
        yield CounterMetricFamily("applyguard_answer_bank_reuses", "Times a stored answer was reused", value=memory[1])
        yield CounterMetricFamily("applyguard_plan_revisions", "Self-corrections (plan revisions after a site error)", value=revisions)
        yield CounterMetricFamily("applyguard_human_questions", "Times the agent paused to ask the human", value=questions)
        yield GaugeMetricFamily("applyguard_paused", "1 when the kill switch is on (no new applications, no submits)", value=1 if self.kill_switch.exists() else 0)


def build_registry(db: Database, kill_switch: Path) -> CollectorRegistry:
    registry = CollectorRegistry()
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)
    registry.register(ApplyGuardCollector(db, kill_switch))
    return registry
