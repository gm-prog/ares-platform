import json
from pathlib import Path

from scripts.payment_telemetry import TelemetryObservation
from scripts.prepare_training_data import FEATURE_ORDER, prepare, write_candidate


def observation(timestamp, phase="normal", latency=12.0, error_rate=0.0):
    return TelemetryObservation(
        timestamp=timestamp,
        service="payment_service",
        window_seconds=1.0,
        request_count=10,
        error_count=0,
        error_rate_pct=error_rate,
        avg_latency_ms=latency,
        avg_success_latency_ms=latency,
        avg_error_latency_ms=None,
        cpu_usage_pct=None,
        packet_loss_pct=None,
        fault_latency_ms=0.0,
        fault_error_rate_pct=0.0,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="detector not ready",
        experiment_phase=phase,
    )


def write_rows(path: Path, rows):
    path.write_text("".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8")


def test_only_explicit_normal_rows_are_selected_and_features_follow_contract(tmp_path):
    dataset = tmp_path / "observations.jsonl"
    normal_early = observation("2026-09-30T10:00:00+00:00", latency=10.0)
    normal_late = observation("2026-09-30T10:00:01+00:00", latency=12.0, error_rate=1.0)
    degraded = observation("2026-09-30T10:00:02+00:00", phase="degraded")
    recovery = observation("2026-09-30T10:00:03+00:00", phase="recovery")
    legacy = normal_early.model_dump(mode="json")
    legacy.pop("experiment_phase")
    dataset.write_text(
        "\n".join(
            [
                degraded.model_dump_json(),
                json.dumps(legacy),
                recovery.model_dump_json(),
                normal_late.model_dump_json(),
                normal_early.model_dump_json(),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = prepare([dataset])

    assert [row.features for row in result.normal_rows] == [(10.0, 0.0), (12.0, 1.0)]
    assert FEATURE_ORDER == ("avg_latency_ms", "error_rate_pct")
    assert result.excluded["degraded"] == 1
    assert result.excluded["recovery"] == 1
    assert result.excluded["unlabelled"] == 1
    assert result.training_ready
    assert result.normalization is not None
    assert result.normalization.latency_mean_ms == 11.0
    assert result.normalization.latency_population_sd_ms == 1.0


def test_tied_timestamps_use_source_as_deterministic_secondary_key(tmp_path):
    timestamp = "2026-09-30T10:00:00+00:00"
    second = tmp_path / "b.jsonl"
    first = tmp_path / "a.jsonl"
    write_rows(second, [observation(timestamp, latency=20.0, error_rate=2.0)])
    write_rows(first, [observation(timestamp, latency=10.0, error_rate=1.0)])

    result = prepare([second, first])

    assert [Path(row.source).name for row in result.normal_rows] == ["a.jsonl", "b.jsonl"]
    assert result.duplicate_timestamps == [(f"{first.as_posix()}:1", f"{second.as_posix()}:1")]
    assert not result.training_ready


def test_malformed_invalid_and_exact_duplicate_rows_are_reported(tmp_path):
    dataset = tmp_path / "quality.jsonl"
    duplicate = observation("2026-09-30T10:00:00+00:00")
    invalid_domain = duplicate.model_dump(mode="json")
    invalid_domain["error_rate_pct"] = 101.0
    missing_feature = duplicate.model_dump(mode="json")
    missing_feature.pop("avg_latency_ms")
    non_finite = duplicate.model_dump_json().replace(
        '"avg_latency_ms":12.0', '"avg_latency_ms":1e999'
    )
    dataset.write_text(
        "\n".join(
            [
                duplicate.model_dump_json(),
                duplicate.model_dump_json(),
                json.dumps(invalid_domain),
                json.dumps(missing_feature),
                "not-json",
                json.dumps(duplicate.model_dump(mode="json") | {"timestamp": "not-a-time"}),
                non_finite,
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = prepare([dataset])
    output = tmp_path / "candidate.jsonl"
    write_candidate(output, result.normal_rows)

    assert len(result.normal_rows) == 2  # valid duplicates are reported, never removed
    assert result.duplicate_timestamps
    assert result.duplicate_observations
    assert len(result.load_issues) == 4
    assert len(result.invalid_rows) == 1
    assert "finite" in result.invalid_rows[0][2]
    assert not result.training_ready
    assert len(output.read_text(encoding="utf-8").splitlines()) == 2
