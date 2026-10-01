"""Small synthetic coverage for chronological backtesting and fold isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from scripts.backtest_anomaly_experiment import expanding_folds, run_backtest
from scripts.run_anomaly_experiment import Candidate
from scripts.test_anomaly_experiment import _write_inputs


def _rows(count: int) -> list[Candidate]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [Candidate(start + timedelta(minutes=i), "source", i, (10.0 + i, 0.0)) for i in range(count)]


def test_expanding_folds_are_chronological_and_deterministic():
    rows = _rows(10)
    folds = expanding_folds(rows)
    assert folds == expanding_folds(list(reversed(rows)))
    assert [len(validation) for _, validation in folds] == [2, 2, 1]
    for index, (train, validation) in enumerate(folds):
        assert train[-1].timestamp < validation[0].timestamp
        assert [row.line_number for row in train] == list(range(len(train)))
        if index:
            assert len(train) > len(folds[index - 1][0])


def test_too_few_normals_fails_clearly():
    with pytest.raises(ValueError, match="at least four normal candidates"):
        expanding_folds(_rows(3))


def test_backtest_isolated_and_byte_deterministic(tmp_path):
    candidate, telemetry = _write_inputs(tmp_path, count=8)
    first = run_backtest(candidate, [telemetry])
    second = run_backtest(candidate, [telemetry])
    assert first == second
    assert first["architecture"] == [2, 4, 1, 4, 2]
    assert first["feature_order"] == ["avg_latency_ms", "error_rate_pct"]
    assert len(first["folds"]) == 3
    for fold in first["folds"]:
        train_count = fold["boundaries"]["training_rows"]
        train_latencies = [10.0 + i for i in range(train_count)]
        assert fold["normalization"]["avg_latency_ms"]["mean"] == pytest.approx(sum(train_latencies) / train_count)
        assert fold["normalization"]["avg_latency_ms"]["mean"] < 10.0 + train_count
        assert fold["autoencoder"]["training_errors"]["n"] == train_count
        assert fold["mean_baseline"]["training_errors"]["n"] == train_count
        assert fold["autoencoder"]["threshold"] == pytest.approx(
            fold["autoencoder"]["training_errors"]["mean"] +
            3 * fold["autoencoder"]["training_errors"]["population_sd"]
        )
        assert fold["mean_baseline"]["threshold"] == pytest.approx(
            fold["mean_baseline"]["training_errors"]["mean"] +
            3 * fold["mean_baseline"]["training_errors"]["population_sd"]
        )
        assert fold["autoencoder"]["degraded"]["n"] == 2
    assert first["training"]["seed"] == 42
    assert len(first["source_inputs"]) == 2
    assert all(len(source["sha256"]) == 64 for source in first["source_inputs"])
