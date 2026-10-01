"""Synthetic tests for whole-source chronological backtesting."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from scripts.run_anomaly_experiment import Candidate
from scripts.run_independent_run_backtest import (
    group_source_runs, render_markdown, run_backtest, walk_forward_folds,
)
from scripts.test_anomaly_experiment import _observation


def _inputs(directory, groups=3):
    start = datetime(2026, 2, 1, tzinfo=timezone.utc)
    candidates = []
    telemetry_paths = []
    for group_index in range(groups):
        source = directory / f"run-{group_index}.jsonl"
        rows = [
            _observation(start + timedelta(days=group_index, minutes=row_index), "normal",
                         10.0 + group_index * 10 + row_index, float(group_index))
            for row_index in range(3)
        ]
        source.write_text("".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8")
        telemetry_paths.append(source)
        candidates.extend({
            "timestamp": row.timestamp.isoformat(), "source": str(source),
            "line_number": line, "features": [row.avg_latency_ms, row.error_rate_pct],
        } for line, row in enumerate(rows, 1))
    degraded_path = directory / "degraded.jsonl"
    degraded_rows = [
        _observation(start + timedelta(days=groups + index), "degraded", 500.0 + index, 50.0)
        for index in range(2)
    ]
    degraded_path.write_text("".join(row.model_dump_json() + "\n" for row in degraded_rows), encoding="utf-8")
    telemetry_paths.append(degraded_path)
    candidate_path = directory / "candidate.jsonl"
    candidate_path.write_text("".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in candidates), encoding="utf-8")
    return candidate_path, telemetry_paths


def test_groups_order_by_earliest_timestamp_and_source():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [
        Candidate(start + timedelta(minutes=3), "b", 2, (13.0, 0.0)),
        Candidate(start + timedelta(minutes=1), "a", 1, (11.0, 0.0)),
        Candidate(start + timedelta(minutes=2), "b", 1, (12.0, 0.0)),
    ]
    groups = group_source_runs(rows)
    assert [source for source, _ in groups] == ["a", "b"]
    assert len(groups[1][1]) == 2


def test_walk_forward_keeps_whole_groups_and_excludes_future_sources():
    groups = group_source_runs([
        Candidate(datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=i, minutes=j),
                  f"run-{i}", j, (float(10 * i + j), 0.0))
        for i in range(3) for j in range(2)
    ])
    folds = walk_forward_folds(groups)
    assert len(folds) == 2
    for index, (training, validation) in enumerate(folds):
        training_sources = {source for source, _ in training}
        assert validation[0] not in training_sources
        assert training_sources == {source for source, _ in groups[:index + 1]}
        assert validation[0] == groups[index + 1][0]


def test_too_few_source_groups_fails_clearly():
    groups = group_source_runs([
        Candidate(datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=i, minutes=j),
                  f"run-{i}", j, (float(10 * i + j), 0.0))
        for i in range(2) for j in range(2)
    ])
    with pytest.raises(ValueError, match="at least 3 distinct normal source groups"):
        walk_forward_folds(groups)


def test_run_backtest_isolation_determinism_and_provenance(tmp_path, monkeypatch):
    import scripts.run_independent_run_backtest as backtest

    candidate, telemetry = _inputs(tmp_path)
    real_train = backtest.train_autoencoder
    trained_models = []

    def train(*args, **kwargs):
        model = real_train(*args, **kwargs)
        trained_models.append(model)
        return model

    monkeypatch.setattr(backtest, "train_autoencoder", train)
    first = run_backtest(candidate, telemetry)
    second = run_backtest(candidate, telemetry)
    assert first == second
    assert len(trained_models) == 4
    assert len({id(model) for model in trained_models}) == 4
    assert first["architecture"] == [2, 4, 1, 4, 2]
    assert first["feature_order"] == ["avg_latency_ms", "error_rate_pct"]
    assert len(first["folds"]) == 2
    for fold in first["folds"]:
        assert fold["validation_source"]["source"] not in {
            item["source"] for item in fold["training_sources"]
        }
        assert fold["training_rows"] == sum(item["rows"] for item in fold["training_sources"])
        assert fold["normalization"]["avg_latency_ms"]["mean"] == pytest.approx(
            sum(10.0 + 10 * int(item["source"].rsplit("run-", 1)[-1].removesuffix(".jsonl")) + j
                for item in fold["training_sources"] for j in range(3)) / fold["training_rows"]
        )
        for method in (fold["autoencoder"], fold["mean_baseline"]):
            assert method["training_errors"]["n"] == fold["training_rows"]
            assert method["threshold"] == pytest.approx(
                method["training_errors"]["mean"] + 3 * method["training_errors"]["population_sd"]
            )
            assert method["degraded"]["n"] == 2
        for method_name in ("autoencoder", "mean_baseline"):
            method_result = fold[method_name]
            assert len(method_result["validation_decisions"]) == fold["validation_rows"]
            assert len(method_result["degraded_decisions"]) == method_result["degraded"]["n"]
            for decision in method_result["validation_decisions"] + method_result["degraded_decisions"]:
                assert decision["method"] == method_name
                assert decision["is_anomaly"] == (decision["score"] > decision["threshold"])
    # Degraded results remain per fold; there is deliberately no aggregate degraded row count.
    assert "degraded_count" not in first["aggregate"]["autoencoder"]
    assert len(first["aggregate"]["autoencoder"]["degraded_results_by_fold"]) == 2
    assert first["source_group_order"][0]["source"].endswith("run-0.jsonl")
    assert len(first["candidate"]["sha256"]) == 64
    assert all(len(source["sha256"]) == 64 for source in first["source_telemetry"])
    assert "has not yet demonstrated" in render_markdown(first).lower()


def test_backtest_fails_with_fewer_than_three_source_groups(tmp_path):
    candidate, telemetry = _inputs(tmp_path, groups=2)
    with pytest.raises(ValueError, match="at least 3 distinct normal source groups"):
        run_backtest(candidate, telemetry)
