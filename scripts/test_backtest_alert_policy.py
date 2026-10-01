"""Synthetic validation for Phase 0.14 alert-policy backtesting."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from scripts.backtest_alert_policy import (
    _decision, _normal_result, group_degraded_contexts, render_markdown,
    run_policy_backtest,
)
from scripts.test_independent_run_backtest import _inputs
from services.anomaly_service.detection_policy import AlertPolicyConfig
from services.anomaly_service.detection_policy import evaluate_alert_policy


def test_degraded_contexts_preserve_source_contiguity_and_chronology():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        {"source": "b", "line_number": 8, "timestamp": (start + timedelta(minutes=8)).isoformat()},
        {"source": "a", "line_number": 3, "timestamp": (start + timedelta(minutes=3)).isoformat()},
        {"source": "a", "line_number": 4, "timestamp": (start + timedelta(minutes=4)).isoformat()},
        {"source": "a", "line_number": 7, "timestamp": (start + timedelta(minutes=7)).isoformat()},
    ]
    contexts = group_degraded_contexts(rows)
    assert [[row["line_number"] for row in context] for context in contexts] == [[3, 4], [7], [8]]


def test_normal_recovery_windows_are_included_in_the_alert_episode():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for index, (verdict, score) in enumerate((
        ("ANOMALOUS", 2.0), ("ANOMALOUS", 2.0),
        ("NORMAL", 0.0), ("NORMAL", 0.0),
    )):
        rows.append({
            "timestamp": (start + timedelta(minutes=index)).isoformat(),
            "source": "normal-run.jsonl", "method": "mean_baseline",
            "verdict": verdict, "score": score, "threshold": 1.0,
        })
    result = _normal_result(rows, AlertPolicyConfig())
    assert result["false_alert_episodes"] == 1
    assert result["normal_windows_inside_alerts"] == 2
    assert result["recovered_alert_episodes"] == 1


def test_policy_backtest_is_deterministic_and_keeps_fold_contexts_separate(tmp_path):
    candidate, telemetry = _inputs(tmp_path)
    policy = AlertPolicyConfig(trigger_consecutive_windows=2, recovery_consecutive_windows=2)
    first = run_policy_backtest(candidate, telemetry, policy)
    second = run_policy_backtest(candidate, telemetry, policy)
    assert first == second
    assert render_markdown(first).encode() == render_markdown(second).encode()
    assert first["policy"]["trigger_consecutive_windows"] == 2
    assert first["policy"]["recovery_consecutive_windows"] == 2
    assert first["repeated_degraded_evaluations"] is True
    assert len(first["folds"]) == 2
    for fold in first["folds"]:
        assert fold["validation_source"]["source"]
        for method in ("mean_baseline", "autoencoder"):
            result = fold["methods"][method]
            assert result["normal"]["validation_normal_windows"] == fold["validation_source"]["rows"]
            assert len(result["degraded_contexts"]) == 1
            context = result["degraded_contexts"][0]
            assert context["degraded_windows"] == 2
            assert context["episodes_detected"] + context["episodes_missed"] == 1
            source_contexts = group_degraded_contexts(result["degraded_decisions"])
            expected = evaluate_alert_policy([_decision(row) for row in source_contexts[0]])
            assert context["states"] == [state.value for state in expected.states]
    # Repeated degraded results are represented by fold/context, with no pooled count.
    assert "degraded_episodes_detected_total" not in first
    assert first["candidate"]["sha256"]
    assert all(source["sha256"] for source in first["source_telemetry"])


def test_baseline_and_autoencoder_use_same_policy_settings(tmp_path):
    candidate, telemetry = _inputs(tmp_path)
    result = run_policy_backtest(
        candidate, telemetry,
        AlertPolicyConfig(trigger_consecutive_windows=1, recovery_consecutive_windows=1),
    )
    for fold in result["folds"]:
        assert set(fold["methods"]) == {"mean_baseline", "autoencoder"}
        for method_name, method in fold["methods"].items():
            assert all(decision["method"] == method_name
                       for decision in method["validation_decisions"])
