from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import hashlib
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
    fault_latency=0.0,
    fault_error_rate=0.0,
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
        fault_latency_ms=fault_latency,
        fault_error_rate_pct=fault_error_rate,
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


def test_pairwise_comparisons_use_unweighted_source_means(tmp_path):
    low_many = write_source(
        tmp_path / "low" / "run-01.jsonl",
        [make_observation(i, request_count=10, window_seconds=2, latency=10) for i in range(8)],
    )
    low_one = write_source(
        tmp_path / "low" / "run-02.jsonl",
        [make_observation(10, request_count=10, window_seconds=2, latency=110)],
    )
    medium = write_source(
        tmp_path / "medium" / "run-01.jsonl",
        [make_observation(20, request_count=10, window_seconds=1, latency=50, error_rate=2)],
    )
    high = write_source(
        tmp_path / "high" / "run-01.jsonl",
        [make_observation(30, request_count=10, window_seconds=0.5, latency=90, error_rate=5)],
    )

    report = analysis.analyze_workload_robustness([low_many, low_one, medium, high])
    by_name = {
        item["comparison"]: item
        for item in report["pairwise_normal_workload_comparisons"]
    }

    assert list(by_name) == ["medium_minus_low", "high_minus_medium", "high_minus_low"]
    medium_low = by_name["medium_minus_low"]["metrics"]
    # Low band is (10 + 110) / 2 = 60 across source means, not (8*10+110)/9.
    assert medium_low["avg_latency_ms"]["lower_band"] == 60.0
    assert medium_low["avg_latency_ms"]["higher_band"] == 50.0
    assert medium_low["avg_latency_ms"]["delta_ms"] == -10.0
    assert medium_low["avg_latency_ms"]["ratio"] == pytest.approx(50 / 60)
    assert medium_low["request_rate_rps"]["delta_rps"] == 5.0
    assert medium_low["error_rate_pct"]["delta_percentage_points"] == 2.0
    assert "ratio" not in medium_low["error_rate_pct"]
    assert by_name["high_minus_medium"]["metrics"]["avg_latency_ms"]["delta_ms"] == 40.0
    assert by_name["high_minus_low"]["metrics"]["avg_latency_ms"]["delta_ms"] == 30.0
    assert report["normal_source_means_by_achieved_band"]["LOW"][0]["normal_windows"] == 8


def test_pairwise_zero_denominators_and_missing_bands_are_explicit():
    records = {
        "LOW": [{
            "mean_request_rate_rps": 0.0,
            "mean_avg_latency_ms": 0.0,
            "mean_error_rate_pct": 0.0,
        }],
        "MEDIUM": [],
        "HIGH": [{
            "mean_request_rate_rps": 12.0,
            "mean_avg_latency_ms": 5.0,
            "mean_error_rate_pct": 3.0,
        }],
    }
    results = analysis._pairwise_workload_comparisons(records)
    medium_low, high_medium, high_low = results
    assert medium_low["metrics"]["request_rate_rps"]["delta_rps"] is None
    assert high_medium["metrics"]["avg_latency_ms"]["delta_ms"] is None
    assert "ratio" not in high_low["metrics"]["request_rate_rps"]
    assert high_low["metrics"]["avg_latency_ms"]["ratio"] is None
    assert analysis._safe_ratio(4.0, 0.0) is None
    assert analysis._safe_ratio(None, 4.0) is None
    assert analysis._safe_ratio(2.0, 4.0) == 0.5
    assert high_low["metrics"]["error_rate_pct"]["delta_percentage_points"] == 3.0
    assert "ratio" not in high_low["metrics"]["error_rate_pct"]


def test_fault_workload_audit_uses_metadata_and_median_bands(tmp_path):
    normal = [
        make_observation(i, phase="normal", request_count=9, window_seconds=1)
        for i in range(2)
    ]  # 9 rps: MEDIUM
    degraded = [
        make_observation(
            10 + i,
            phase="degraded",
            request_count=2,
            window_seconds=1,
            latency=800,
            error_rate=50,
            fault_latency=500,
            fault_error_rate=0,
        )
        for i in range(3)
    ]  # 2 rps: LOW; configured profile is not inferred from outcomes
    second_profile = [
        make_observation(
            20,
            phase="degraded",
            request_count=4,
            window_seconds=1,
            fault_latency=0,
            fault_error_rate=50,
        )
    ]
    path = write_source(
        tmp_path / "phase-0.15" / "run-01.jsonl", normal + degraded + second_profile
    )

    # Normal inputs remain required, so use a separate normal campaign source.
    normal_input = write_source(
        tmp_path / "phase-0.17" / "low" / "normal.jsonl",
        [make_observation(40, request_count=5, window_seconds=2)],
    )
    report = analysis.analyze_workload_robustness([normal_input], fault_paths=[path])
    audit = report["fault_workload_confounding"]
    effect = next(
        item
        for item in audit["source_level_effects"]
        if item["configured_fault_profile"]["fault_latency_ms"] == 500.0
    )
    assert effect["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert effect["normal_request_rate_rps"]["mean"] == 9.0
    assert effect["normal_request_rate_rps"]["median"] == 9.0
    assert effect["normal_request_rate_rps"]["population_sd"] == 0.0
    assert effect["degraded_request_rate_rps"]["mean"] == 2.0
    assert effect["degraded_minus_normal_request_rate_delta_rps"] == -7.0
    assert effect["degraded_to_normal_request_rate_ratio"] == pytest.approx(2 / 9)
    assert effect["normal_band"] == "MEDIUM"
    assert effect["degraded_band"] == "LOW"
    assert effect["workload_band_shift"] is True
    profile = effect["configured_fault_profile"]
    assert profile == {
        "fault_latency_ms": 500.0,
        "fault_error_rate_pct": 0.0,
        "known": True,
    }
    assert len(audit["profile_aggregates"]) == 2
    combined = next(
        item
        for item in audit["profile_aggregates"]
        if item["configured_fault_profile"]["fault_latency_ms"] == 500.0
    )
    assert combined["runs_where_degraded_request_rate_decreased"] == 1


def test_fault_profile_is_unknown_when_metadata_missing_not_inferred(tmp_path):
    path = write_source(
        tmp_path / "unknown-profile.jsonl",
        [
            make_observation(0, phase="normal", request_count=10, window_seconds=1),
            make_observation(
                1,
                phase="degraded",
                request_count=1,
                window_seconds=1,
                latency=900,
                error_rate=50,
                fault_latency=500,
                fault_error_rate=None,
            ),
        ],
    )
    normal_input = write_source(tmp_path / "normal.jsonl", [make_observation(2)])
    report = analysis.analyze_workload_robustness([normal_input], fault_paths=[path])
    effect = report["fault_workload_confounding"]["source_level_effects"][0]
    assert effect["configured_fault_profile"] == {
        "fault_latency_ms": 500.0,
        "fault_error_rate_pct": None,
        "known": False,
    }


def test_fault_quality_counts_duplicates_and_invalid_rows(tmp_path):
    observation = make_observation(0, phase="normal")
    fault_path = tmp_path / "quality-fault.jsonl"
    fault_path.write_text(
        observation.model_dump_json() + "\n"
        + observation.model_dump_json() + "\n"
        + make_observation(1, phase="degraded").model_dump_json() + "\n"
        + '{"timestamp":"bad"}\n'
        + "not json\n\n",
        encoding="utf-8",
        newline="\n",
    )
    normal = write_source(tmp_path / "normal-run.jsonl", [make_observation(2)])
    report = analysis.analyze_workload_robustness([normal], fault_paths=[fault_path])
    quality = report["fault_workload_confounding"]["data_quality"]
    assert quality["invalid_rows"] == 1
    assert quality["malformed_rows"] == 1
    assert quality["blank_lines"] == 1
    assert quality["duplicate_timestamps"] >= 1
    assert quality["exact_duplicate_observations"] == 1
    assert report["fault_workload_confounding"]["source_level_effects"][0]["normal_line_numbers"] == [1, 2]


def test_fault_and_normal_inputs_must_be_separate(tmp_path):
    path = write_source(tmp_path / "same.jsonl", [make_observation(0)])
    with pytest.raises(ValueError, match="must be separate"):
        analysis.analyze_workload_robustness([path], fault_paths=[path])


def test_pairwise_and_fault_audit_end_to_end_cli_is_deterministic(tmp_path, monkeypatch):
    normal_paths = [
        write_source(
            tmp_path / "phase-0.17" / band / "run.jsonl",
            [make_observation(i, request_count=count, window_seconds=duration, latency=latency)],
        )
        for i, band, count, duration, latency in (
            (0, "low", 5, 1, 10),
            (1, "medium", 9, 1, 20),
            (2, "high", 15, 1, 30),
        )
    ]
    fault_path = write_source(
        tmp_path / "phase-0.15" / "fault.jsonl",
        [
            make_observation(10, phase="normal", request_count=9, window_seconds=1),
            make_observation(
                11,
                phase="degraded",
                request_count=2,
                window_seconds=1,
                fault_latency=500,
                fault_error_rate=0,
            ),
        ],
    )
    output = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "analyze_workload_robustness.py",
            *map(str, normal_paths),
            "--fault-telemetry",
            str(fault_path),
            "--output-dir",
            str(output),
        ],
    )
    assert analysis.main() == 0
    json_path = output / "workload-robustness.json"
    markdown_path = output / "workload-robustness.md"
    first_json = json_path.read_bytes()
    first_markdown = markdown_path.read_bytes()
    report = json.loads(first_json)
    assert report["feature_contract"]["detector_features"] == [
        "avg_latency_ms",
        "error_rate_pct",
    ]
    assert report["feature_contract"]["context_only_metrics"] == ["request_rate_rps"]
    assert len(report["pairwise_normal_workload_comparisons"]) == 3
    assert report["fault_workload_confounding"]["status"] == "available"
    profile = report["fault_workload_confounding"]["source_level_effects"][0][
        "configured_fault_profile"
    ]
    assert (profile["fault_latency_ms"], profile["fault_error_rate_pct"]) == (500.0, 0.0)
    assert "causal estimate" in report["fault_workload_confounding"]["interpretation"]
    assert "LOW" in first_markdown.decode("utf-8")
    assert analysis.main() == 0
    assert json_path.read_bytes() == first_json
    assert markdown_path.read_bytes() == first_markdown


def test_fault_audit_is_explicitly_unavailable_when_not_requested(tmp_path):
    normal = write_source(tmp_path / "normal.jsonl", [make_observation(0)])
    report = analysis.analyze_workload_robustness([normal])
    assert report["fault_workload_confounding"] == {"status": "not_requested"}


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
