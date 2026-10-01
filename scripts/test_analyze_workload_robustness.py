from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

import pytest

from scripts import analyze_workload_robustness as analysis
from scripts.payment_telemetry import TelemetryObservation

BASE = datetime(2026, 10, 1, tzinfo=timezone.utc)


def make_observation(
    index,
    *,
    phase="normal",
    request_count=10,
    window_seconds=2.0,
    latency=10.0,
    error_rate=0.0,
):
    error_count = round(request_count * error_rate / 100)
    return TelemetryObservation(
        timestamp=BASE + timedelta(seconds=index),
        service="payment_service",
        window_seconds=window_seconds,
        request_count=request_count,
        error_count=error_count,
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
        detector_skip_reason="detector is not ready",
        experiment_phase=phase,
    )


def write_source(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(row.model_dump_json() + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )
    return path


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        (0.0, "LOW"),
        (6.99, "LOW"),
        (7.0, "MEDIUM"),
        (11.99, "MEDIUM"),
        (12.0, "HIGH"),
        (100.0, "HIGH"),
    ],
)
def test_default_band_boundaries(rate, expected):
    assert analysis.classify_workload_band(rate, low_max_rps=7.0, medium_max_rps=12.0) == expected


def test_custom_band_boundaries():
    assert analysis.classify_workload_band(4.99, low_max_rps=5.0, medium_max_rps=10.0) == "LOW"
    assert analysis.classify_workload_band(5.0, low_max_rps=5.0, medium_max_rps=10.0) == "MEDIUM"
    assert analysis.classify_workload_band(9.99, low_max_rps=5.0, medium_max_rps=10.0) == "MEDIUM"
    assert analysis.classify_workload_band(10.0, low_max_rps=5.0, medium_max_rps=10.0) == "HIGH"


@pytest.mark.parametrize(
    ("low_max", "medium_max"),
    [
        (12.0, 12.0),
        (15.0, 12.0),
        (0.0, 12.0),
        (-1.0, 12.0),
        (float("nan"), 12.0),
        (7.0, float("inf")),
    ],
)
def test_rejects_invalid_band_boundaries(tmp_path, low_max, medium_max):
    with pytest.raises(ValueError):
        analysis.analyze_workload_robustness(
            [tmp_path / "unused.jsonl"], low_max_rps=low_max, medium_max_rps=medium_max
        )


def test_classifies_windows_by_achieved_rate_and_recovers_preset_from_path(tmp_path):
    low = write_source(
        tmp_path / "phase-0.17" / "low" / "independent-01.jsonl",
        [make_observation(i, window_seconds=2.0) for i in range(3)],  # 5 rps
    )
    medium = write_source(
        tmp_path / "phase-0.17" / "medium" / "independent-01.jsonl",
        [make_observation(i, window_seconds=1.0) for i in range(3)],  # 10 rps
    )
    high = write_source(
        tmp_path / "phase-0.17" / "high" / "independent-01.jsonl",
        [make_observation(i, window_seconds=0.5) for i in range(3)],  # 20 rps
    )

    report = analysis.analyze_workload_robustness([low, medium, high])

    sources = {source["source"]: source for source in report["sources"]}
    low_source = sources[low.resolve().as_posix()]
    assert low_source["requested_workload_preset"] == "low"
    assert low_source["windows_by_achieved_band"] == {"LOW": 3, "MEDIUM": 0, "HIGH": 0}
    medium_source = sources[medium.resolve().as_posix()]
    assert medium_source["requested_workload_preset"] == "medium"
    assert medium_source["windows_by_achieved_band"] == {"LOW": 0, "MEDIUM": 3, "HIGH": 0}
    high_source = sources[high.resolve().as_posix()]
    assert high_source["requested_workload_preset"] == "high"
    assert high_source["windows_by_achieved_band"] == {"LOW": 0, "MEDIUM": 0, "HIGH": 3}
    assert report["band_summary"]["LOW"]["windows"] == 3
    assert report["band_summary"]["MEDIUM"]["windows"] == 3
    assert report["band_summary"]["HIGH"]["windows"] == 3
    assert report["feature_contract"]["detector_features"] == [
        "avg_latency_ms",
        "error_rate_pct",
    ]
    assert report["feature_contract"]["context_only_metrics"] == ["request_rate_rps"]


def test_requested_preset_is_not_treated_as_achieved_rate(tmp_path):
    # Parent directory says "low", but measured windows achieve 20 rps.
    path = write_source(
        tmp_path / "phase-0.17" / "low" / "independent-01.jsonl",
        [make_observation(i, window_seconds=0.5) for i in range(2)],
    )

    report = analysis.analyze_workload_robustness([path])

    source = report["sources"][0]
    assert source["requested_workload_preset"] == "low"
    assert source["windows_by_achieved_band"] == {"LOW": 0, "MEDIUM": 0, "HIGH": 2}
    cross = report["requested_preset_vs_achieved_band"]["low"]
    assert cross["sources"] == 1
    assert cross["windows"] == 2
    assert cross["windows_by_achieved_band"] == {"LOW": 0, "MEDIUM": 0, "HIGH": 2}


def test_phase_request_rate_summary_exposes_fault_workload_confounding(tmp_path):
    rows = (
        [make_observation(i, phase="normal", window_seconds=1.0) for i in range(2)]  # 10 rps
        + [make_observation(10 + i, phase="degraded", window_seconds=0.5) for i in range(2)]  # 20 rps
        + [make_observation(20 + i, phase="recovery", window_seconds=1.0) for i in range(2)]  # 10 rps
    )
    path = write_source(tmp_path / "phase-0.15" / "independent-01.jsonl", rows)

    report = analysis.analyze_workload_robustness([path])

    summary = report["phase_request_rate_summary"]
    assert summary["normal"]["windows"] == 2
    assert summary["normal"]["request_rate_rps"]["mean"] == 10.0
    assert summary["degraded"]["windows"] == 2
    assert summary["degraded"]["request_rate_rps"]["mean"] == 20.0
    assert summary["recovery"]["windows"] == 2
    assert summary["recovery"]["request_rate_rps"]["mean"] == 10.0
    assert (
        summary["degraded"]["request_rate_rps"]["mean"]
        > summary["normal"]["request_rate_rps"]["mean"]
    )
    source = report["sources"][0]
    assert source["requested_workload_preset"] is None
    assert source["windows_by_experiment_phase"] == {
        "normal": 2,
        "degraded": 2,
        "recovery": 2,
        "unlabelled": 0,
    }


def test_glob_expansion_and_duplicate_patterns(tmp_path, monkeypatch):
    first = write_source(tmp_path / "a.jsonl", [make_observation(0)])
    write_source(tmp_path / "b.jsonl", [make_observation(1)])
    pattern = str(tmp_path / "*.jsonl")
    output_dir = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "analyze_workload_robustness.py",
            pattern,
            str(first),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert analysis.main() == 0
    report = json.loads((output_dir / "workload-robustness.json").read_text(encoding="utf-8"))

    # The glob matches both files and the explicit duplicate is analyzed once.
    assert len(report["sources"]) == 2
    assert report["source_ordering"] == sorted(report["source_ordering"])


def test_recursive_glob_expansion(tmp_path, monkeypatch):
    nested = write_source(
        tmp_path / "phase-0.17" / "low" / "independent-01.jsonl",
        [make_observation(0)],
    )
    write_source(
        tmp_path / "phase-0.17" / "high" / "independent-01.jsonl",
        [make_observation(1)],
    )
    pattern = str(tmp_path / "phase-0.17" / "**" / "*.jsonl")
    output_dir = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        ["analyze_workload_robustness.py", pattern, "--output-dir", str(output_dir)],
    )

    assert analysis.main() == 0
    report = json.loads((output_dir / "workload-robustness.json").read_text(encoding="utf-8"))

    assert len(report["sources"]) == 2
    assert nested.resolve().as_posix() in report["source_ordering"]


def test_missing_source_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        analysis.analyze_workload_robustness([tmp_path / "does-not-exist.jsonl"])


def test_zero_duration_windows_are_counted_as_unclassifiable(tmp_path):
    path = write_source(
        tmp_path / "run.jsonl",
        [make_observation(0, window_seconds=0.0), make_observation(1, window_seconds=1.0)],
    )

    report = analysis.analyze_workload_robustness([path])

    source = report["sources"][0]
    assert source["unclassifiable_windows"] == 1
    assert source["windows_by_achieved_band"] == {"LOW": 0, "MEDIUM": 1, "HIGH": 0}


def test_feature_statistics_by_band(tmp_path):
    rows = [
        make_observation(0, window_seconds=2.0, latency=10.0, error_rate=0.0),  # 5 rps LOW
        make_observation(1, window_seconds=2.0, latency=20.0, error_rate=5.0),  # 5 rps LOW
        make_observation(2, window_seconds=1.0, latency=30.0, error_rate=10.0),  # 10 rps MEDIUM
    ]
    path = write_source(tmp_path / "run.jsonl", rows)

    report = analysis.analyze_workload_robustness([path])

    source = report["sources"][0]
    low_latency = source["feature_statistics_by_band"]["LOW"]["avg_latency_ms"]
    assert low_latency["count"] == 2
    assert low_latency["mean"] == 15.0
    medium_latency = source["feature_statistics_by_band"]["MEDIUM"]["avg_latency_ms"]
    assert medium_latency["count"] == 1
    assert medium_latency["mean"] == 30.0
    assert report["band_summary"]["LOW"]["avg_latency_ms"]["mean"] == 15.0
    assert report["band_summary"]["LOW"]["source_runs"] == 1


def test_data_quality_counts_malformed_and_blank_lines(tmp_path):
    path = tmp_path / "mixed.jsonl"
    rows = [make_observation(0), make_observation(1)]
    path.write_text(
        "".join(row.model_dump_json() + "\n" for row in rows) + "not json\n\n",
        encoding="utf-8",
        newline="\n",
    )

    report = analysis.analyze_workload_robustness([path])

    assert report["data_quality"]["counts"]["malformed_rows"] == 1
    assert report["data_quality"]["counts"]["blank_lines"] == 1
    assert report["data_quality"]["valid_rows_analyzed"] == 2
    assert report["data_quality"]["issues_could_affect_descriptive_analysis"] is True


def test_custom_boundaries_flow_into_report(tmp_path):
    source = write_source(
        tmp_path / "run.jsonl",
        [make_observation(0, window_seconds=1.0)],  # 10 rps
    )

    report = analysis.analyze_workload_robustness(
        [source], low_max_rps=5.0, medium_max_rps=10.0
    )

    assert report["workload_band_config"]["low_max_rps"] == 5.0
    assert report["workload_band_config"]["medium_max_rps"] == 10.0
    # 10 rps sits at the medium boundary, so it is HIGH under custom boundaries.
    assert report["sources"][0]["windows_by_achieved_band"] == {
        "LOW": 0,
        "MEDIUM": 0,
        "HIGH": 1,
    }


def test_main_writes_deterministic_json_and_markdown(tmp_path, monkeypatch):
    source = write_source(
        tmp_path / "phase-0.17" / "low" / "independent-01.jsonl",
        [make_observation(i, window_seconds=2.0) for i in range(2)],
    )
    output_dir = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        ["analyze_workload_robustness.py", str(source), "--output-dir", str(output_dir)],
    )

    assert analysis.main() == 0
    json_path = output_dir / "workload-robustness.json"
    markdown_path = output_dir / "workload-robustness.md"
    first_json = json_path.read_text(encoding="utf-8")
    first_markdown = markdown_path.read_text(encoding="utf-8")
    report = json.loads(first_json)
    assert report["workload_band_config"]["low_max_rps"] == 7.0
    assert report["workload_band_config"]["medium_max_rps"] == 12.0
    assert "Workload band configuration" in first_markdown
    assert "Requested preset vs achieved workload band" in first_markdown
    assert "Achieved request rate by experiment phase" in first_markdown

    # A rerun over the same inputs produces identical bytes.
    assert analysis.main() == 0
    assert json_path.read_text(encoding="utf-8") == first_json
    assert markdown_path.read_text(encoding="utf-8") == first_markdown


def test_main_reports_failure_and_returns_nonzero(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "analyze_workload_robustness.py",
            str(tmp_path / "missing.jsonl"),
            "--output-dir",
            str(tmp_path / "out"),
        ],
    )

    assert analysis.main() == 1
    captured = capsys.readouterr()
    assert "does-not-exist" not in captured.out
    assert "missing.jsonl" in captured.err
