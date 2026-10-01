from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

import pytest

from scripts import analyze_phase_0_18_evaluation as analysis
from scripts.payment_telemetry import TelemetryObservation

BASE = datetime(2026, 10, 1, tzinfo=timezone.utc)


def _observation(
    index: int,
    *,
    rate: int,
    phase: str = "normal",
    latency: float = 10.0,
    error_rate: float = 0.0,
    fault_latency: float | None = 0.0,
    fault_error_rate: float | None = 0.0,
) -> TelemetryObservation:
    count = rate
    errors = round(count * error_rate / 100)
    return TelemetryObservation(
        timestamp=BASE + timedelta(seconds=index),
        service="payment_service",
        window_seconds=1.0,
        request_count=count,
        error_count=errors,
        error_rate_pct=error_rate,
        avg_latency_ms=latency,
        avg_success_latency_ms=latency,
        avg_error_latency_ms=None,
        cpu_usage_pct=None,
        packet_loss_pct=None,
        fault_latency_ms=fault_latency,
        fault_error_rate_pct=fault_error_rate,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="detector is not ready",
        experiment_phase=phase,
    )


def _write_source(path: Path, rows: list[TelemetryObservation]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(row.model_dump_json() + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )
    return path.resolve()


def _decision(source: Path, line: int, row: TelemetryObservation, method: str, anomaly: bool):
    return {
        "timestamp": row.timestamp.isoformat(),
        "source": source.as_posix(),
        "line_number": line,
        "method": method,
        "score": 1.0 if anomaly else 0.0,
        "threshold": 0.5,
        "verdict": "ANOMALOUS" if anomaly else "NORMAL",
        "is_anomaly": anomaly,
    }


def _fixture(tmp_path: Path):
    source_rows = {
        "run-a": [(_observation(0, rate=4, latency=9.0), "normal")],
        "run-b": [
            (_observation(1, rate=5, latency=12.0), "normal"),
            (_observation(2, rate=9, latency=13.0), "normal"),
        ],
        "run-c": [(_observation(3, rate=15, latency=14.0), "normal")],
        "run-d": [
            (_observation(4, rate=10, latency=15.0), "normal"),
            (
                _observation(
                    5,
                    rate=5,
                    phase="degraded",
                    latency=500.0,
                    fault_latency=500.0,
                    fault_error_rate=0.0,
                ),
                "degraded",
            ),
            (
                _observation(
                    6,
                    rate=9,
                    phase="degraded",
                    latency=18.0,
                    error_rate=50.0,
                    fault_latency=0.0,
                    fault_error_rate=50.0,
                ),
                "degraded",
            ),
        ],
    }
    paths = {}
    rows_by_source = {}
    for name, pairs in source_rows.items():
        rows = [row for row, _phase in pairs]
        path = _write_source(tmp_path / f"{name}.jsonl", rows)
        paths[name] = path
        rows_by_source[name] = rows

    groups = [
        {"source": paths[name].as_posix(), "rows": len(rows_by_source[name])}
        for name in source_rows
    ]
    folds = []
    for fold_index, validation_name in enumerate(("run-b", "run-c", "run-d"), start=1):
        validation_source = paths[validation_name]
        normal_rows = [
            (line, row)
            for line, row in enumerate(rows_by_source[validation_name], start=1)
            if row.experiment_phase == "normal"
        ]
        methods = {}
        for method in analysis.METHODS:
            validation_decisions = []
            for line, row in normal_rows:
                anomaly = (
                    (method == "autoencoder" and validation_name == "run-b" and line == 1)
                    or (method == "mean_baseline" and validation_name == "run-b" and line == 2)
                    or (validation_name == "run-d" and method == "autoencoder")
                )
                validation_decisions.append(
                    _decision(validation_source, line, row, method, anomaly)
                )
            degraded_decisions = []
            fault_path = paths["run-d"]
            for line, row in enumerate(rows_by_source["run-d"], start=1):
                if row.experiment_phase != "degraded":
                    continue
                anomaly = method == "autoencoder" or (
                    method == "mean_baseline" and row.fault_latency_ms == 500.0
                )
                degraded_decisions.append(
                    _decision(fault_path, line, row, method, anomaly)
                )
            methods[method] = {
                "threshold": fold_index / 10 if method == "autoencoder" else fold_index * 2.0,
                "false_positives": sum(item["is_anomaly"] for item in validation_decisions),
                "true_positives": sum(item["is_anomaly"] for item in degraded_decisions),
                "validation_decisions": validation_decisions,
                "degraded_decisions": degraded_decisions,
            }
        folds.append(
            {
                "fold": fold_index,
                "training_sources": groups[:fold_index],
                "validation_source": groups[fold_index],
                **methods,
            }
        )

    candidate_path = _write_source(
        tmp_path / "candidate.jsonl", [_observation(20, rate=5), _observation(21, rate=6)]
    )
    evaluation = {
        "candidate": {
            "path": candidate_path.as_posix(),
            "sha256": hashlib.sha256(candidate_path.read_bytes()).hexdigest(),
        },
        "source_group_order": groups,
        "source_telemetry": [
            {
                "path": path.as_posix(),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in paths.values()
        ],
        "feature_order": ["avg_latency_ms", "error_rate_pct"],
        "architecture": [2, 4, 1, 4, 2],
        "training": {"seed": 42, "epochs": 500},
        "threshold_rule": "training reconstruction error mean + 3 x population SD",
        "comparison": {"assessment": "Inconclusive", "rationale": "fixture"},
        "folds": folds,
    }
    evaluation_path = tmp_path / "independent-run.json"
    evaluation_path.write_text(json.dumps(evaluation), encoding="utf-8")
    return evaluation, evaluation_path, list(paths.values())


@pytest.mark.parametrize(
    ("rate", "expected"),
    [(6.99, "LOW"), (7.0, "MEDIUM"), (11.99, "MEDIUM"), (12.0, "HIGH")],
)
def test_classifies_workload_band_boundaries(rate, expected):
    assert analysis.classify_workload_band(rate) == expected


def test_source_aware_validation_fp_aggregation_and_degraded_profiles(tmp_path):
    evaluation, _path, telemetry = _fixture(tmp_path)
    report = analysis.analyze_evaluation(evaluation, telemetry)

    assert report["fold_count"] == 3
    medium_ae = report["validation_normal"]["autoencoder"]["by_workload_band"]["MEDIUM"]
    assert medium_ae["eligible_validation_source_runs"] == 2
    assert medium_ae["validation_windows"] == 2
    assert medium_ae["false_positives"] == 1
    assert medium_ae["false_positive_rate"] == 0.5
    assert medium_ae["mean_source_run_false_positive_rate"] == 0.5
    assert sorted(item["false_positive_rate"] for item in medium_ae["per_source_run"]) == [0.0, 1.0]

    low_ae = next(
        item
        for item in report["degraded_evaluation"]["autoencoder"]["source_profile_band"]
        if item["configured_fault_profile"]["fault_latency_ms"] == 500.0
    )
    assert low_ae["achieved_workload_band"] == "LOW"
    assert low_ae["configured_fault_profile"] == {
        "fault_latency_ms": 500.0,
        "fault_error_rate_pct": 0.0,
        "known": True,
    }
    assert len(low_ae["fold_by_fold"]) == 3
    assert low_ae["minimum_recall"] == 1.0

    baseline_contexts = report["degraded_evaluation"]["mean_baseline"]["source_profile_band"]
    error_only = next(
        item for item in baseline_contexts
        if item["configured_fault_profile"]["fault_error_rate_pct"] == 50.0
    )
    assert error_only["achieved_workload_band"] == "MEDIUM"
    assert {item["recall"] for item in error_only["fold_by_fold"]} == {0.0}
    assert report["threshold_stability"]["autoencoder"]["min"] == 0.1
    assert report["threshold_stability"]["autoencoder"]["max"] == 0.3
    assert report["observed_fold_comparison"]["existing_evaluator_comparison"]["assessment"] == "Inconclusive"


def test_rejects_duplicate_source_line_decisions(tmp_path):
    evaluation, _path, telemetry = _fixture(tmp_path)
    decisions = evaluation["folds"][0]["autoencoder"]["validation_decisions"]
    decisions.append(dict(decisions[0]))
    with pytest.raises(ValueError, match="duplicate normal decision"):
        analysis.analyze_evaluation(evaluation, telemetry)


def test_rejects_missing_telemetry_row_for_decision(tmp_path):
    evaluation, _path, telemetry = _fixture(tmp_path)
    evaluation["folds"][0]["autoencoder"]["validation_decisions"][0]["line_number"] = 99
    with pytest.raises(ValueError, match="no telemetry row matches"):
        analysis.analyze_evaluation(evaluation, telemetry)


def test_rejects_duplicate_source_file_inputs(tmp_path):
    evaluation, _path, telemetry = _fixture(tmp_path)
    with pytest.raises(ValueError, match="duplicate telemetry input path"):
        analysis.analyze_evaluation(evaluation, [*telemetry, telemetry[0]])


def test_repeated_outputs_are_byte_identical(tmp_path, monkeypatch):
    _evaluation, evaluation_path, telemetry = _fixture(tmp_path)
    output = tmp_path / "output"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "analyze_phase_0_18_evaluation.py",
            "--evaluation",
            str(evaluation_path),
            "--telemetry",
            *map(str, telemetry),
            "--output-dir",
            str(output),
        ],
    )
    assert analysis.main() == 0
    json_path = output / "workload-stratified.json"
    markdown_path = output / "workload-stratified.md"
    first_json = json_path.read_bytes()
    first_markdown = markdown_path.read_bytes()
    assert analysis.main() == 0
    assert json_path.read_bytes() == first_json
    assert markdown_path.read_bytes() == first_markdown
