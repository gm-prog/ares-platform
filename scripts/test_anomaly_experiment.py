"""Focused tests for the one-off Phase 0.11 experiment."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from scripts.run_anomaly_experiment import (
    Candidate,
    ExperimentAutoencoder,
    autoencoder_errors,
    chronological_split,
    load_candidates,
    load_degraded,
    mean_baseline_errors,
    normalized_vectors,
    run_experiment,
    render_markdown,
    train_autoencoder,
    training_threshold,
)
from scripts.payment_telemetry import TelemetryObservation
from services.anomaly_service.normalization import DetectorNormalization


def _observation(timestamp: datetime, phase: str, latency: float, error_rate: float) -> TelemetryObservation:
    return TelemetryObservation(
        timestamp=timestamp, service="payment_service", window_seconds=1.0,
        request_count=10, error_count=round(error_rate / 10), error_rate_pct=error_rate,
        avg_latency_ms=latency, avg_success_latency_ms=latency, avg_error_latency_ms=None,
        cpu_usage_pct=None, packet_loss_pct=None, fault_latency_ms=0.0,
        fault_error_rate_pct=0.0, detector_evaluated=False, detector_result=None,
        detector_skip_reason="unavailable", experiment_phase=phase,
    )


def _write_inputs(directory, count=10):
    telemetry = directory / "source.jsonl"
    candidate = directory / "candidate.jsonl"
    times = [datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=index) for index in range(count + 3)]
    observations = [
        *[_observation(times[i], "normal", 10.0 + i, 0.0) for i in range(count)],
        _observation(times[count], "degraded", 600.0, 50.0),
        _observation(times[count + 1], "recovery", 30.0, 0.0),
        _observation(times[count + 2], "degraded", 700.0, 30.0),
    ]
    telemetry.write_text("".join(row.model_dump_json() + "\n" for row in observations), encoding="utf-8")
    entries = []
    for line, row in enumerate(observations[:count], start=1):
        entries.append({"timestamp": row.timestamp.isoformat(), "source": str(telemetry), "line_number": line,
                        "features": [row.avg_latency_ms, row.error_rate_pct]})
    candidate.write_text("".join(json.dumps(item, sort_keys=True, separators=(",", ":")) + "\n" for item in entries), encoding="utf-8")
    return candidate, telemetry


def test_chronological_split_is_deterministic_and_before_normalization():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [Candidate(base + timedelta(minutes=i), "source", i, (float(i), 0.0)) for i in range(10)]
    train, holdout = chronological_split(rows)
    assert len(train) == 8
    assert [row.raw[0] for row in train] == list(map(float, range(8)))
    assert [row.raw[0] for row in holdout] == [8.0, 9.0]
    normalization = DetectorNormalization.fit_normal_vectors(row.raw for row in train)
    assert normalization.latency_mean_ms == pytest.approx(3.5)
    assert normalization.latency_mean_ms != pytest.approx(4.5)


def test_candidate_provenance_and_explicit_degraded_selection(tmp_path):
    candidate, telemetry = _write_inputs(tmp_path)
    rows = load_candidates(candidate)
    degraded = load_degraded([telemetry])
    assert len(rows) == 10
    assert len(degraded) == 2
    normalization = DetectorNormalization.fit_normal_vectors(row.raw for row in rows[:8])
    transformed = normalized_vectors(rows[8:], normalization)
    assert transformed[0][0] < transformed[1][0]


def test_model_architecture_and_fixed_seed_training():
    vectors = [[-1.0, 0.0], [-0.5, 0.0], [0.5, 0.0], [1.0, 0.0]]
    first = train_autoencoder(vectors, seed=7, epochs=25, learning_rate=0.01)
    second = train_autoencoder(vectors, seed=7, epochs=25, learning_rate=0.01)
    assert isinstance(first, ExperimentAutoencoder)
    assert first.encoder[0].in_features == 2
    assert first.encoder[0].out_features == 4
    assert first.encoder[2].out_features == 1
    assert first.decoder[0].in_features == 1
    assert first.decoder[0].out_features == 4
    assert first.decoder[2].out_features == 2
    assert all((first.state_dict()[key] == second.state_dict()[key]).all() for key in first.state_dict())
    assert autoencoder_errors(first, vectors) == autoencoder_errors(second, vectors)


def test_mean_baseline_and_train_only_threshold():
    train = [[0.0, 0.0], [2.0, 0.0]]
    assert mean_baseline_errors(train, [[1.0, 0.0], [3.0, 0.0]]) == [0.0, 2.0]
    assert training_threshold([1.0, 3.0]) == pytest.approx(5.0)
    assert training_threshold([1.0, 3.0]) == training_threshold([1.0, 3.0])


def test_experiment_metadata_and_group_separation(tmp_path):
    candidate, telemetry = _write_inputs(tmp_path)
    result = run_experiment(candidate, [telemetry], tmp_path / "artifacts-one")
    repeated = run_experiment(candidate, [telemetry], tmp_path / "artifacts-two")
    assert result["split"]["training_rows"] == 8
    assert result["split"]["held_out_normal_rows"] == 2
    assert result["degraded_rows"] == 2
    assert result["feature_order"] == ["avg_latency_ms", "error_rate_pct"]
    assert result["architecture"] == [2, 4, 1, 4, 2]
    assert result["training"]["seed"] == 42
    assert result["training"]["epochs"] == 500
    assert result["training"]["optimizer"] == "Adam"
    assert result["training"]["learning_rate"] == 0.01
    assert "threshold" in result["autoencoder"]
    assert "threshold" in result["mean_baseline"]
    assert (tmp_path / "artifacts-one/experiment.json").read_bytes() == (tmp_path / "artifacts-two/experiment.json").read_bytes()
    assert (tmp_path / "artifacts-one/weights.json").read_bytes() == (tmp_path / "artifacts-two/weights.json").read_bytes()
    assert render_markdown(result) == render_markdown(repeated)
