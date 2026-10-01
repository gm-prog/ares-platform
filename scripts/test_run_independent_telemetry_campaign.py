from __future__ import annotations

import pytest

from scripts import run_independent_telemetry_campaign as runner


def valid_inventory():
    return {"valid_jsonl": True, "phase_metadata_present": True}


def test_one_run_uses_stable_numbered_file_and_selected_fault_profile(tmp_path, monkeypatch):
    calls = []

    def fake_campaign(**kwargs):
        calls.append(kwargs)
        kwargs["output"].write_text("mock source\n", encoding="utf-8")
        return valid_inventory()

    monkeypatch.setattr(runner, "campaign", fake_campaign)
    result = runner.run_independent_campaigns(
        runs=1,
        output_dir=tmp_path / "campaigns",
        windows_per_phase=3,
        request_count=5,
        interval_seconds=0.2,
        degraded_latency_ms=500,
        degraded_error_rate_pct=0,
    )

    assert [item["output"].name for item in calls] == ["independent-01.jsonl"]
    assert calls[0]["windows_per_phase"] == 3
    assert calls[0]["request_count"] == 5
    assert calls[0]["interval_seconds"] == 0.2
    assert calls[0]["degraded_latency_ms"] == 500
    assert calls[0]["degraded_error_rate_pct"] == 0
    assert result[0]["run"] == 1
    assert result[0]["source"].endswith("independent-01.jsonl")


def test_multiple_runs_use_separate_files_and_stop_in_order(tmp_path, monkeypatch):
    outputs = []

    def fake_campaign(**kwargs):
        outputs.append(kwargs["output"])
        kwargs["output"].write_text("data\n", encoding="utf-8")
        return valid_inventory()

    monkeypatch.setattr(runner, "campaign", fake_campaign)
    result = runner.run_independent_campaigns(runs=3, output_dir=tmp_path)

    assert [path.name for path in outputs] == [
        "independent-01.jsonl",
        "independent-02.jsonl",
        "independent-03.jsonl",
    ]
    assert len({path.resolve() for path in outputs}) == 3
    assert len(result) == 3


def test_refuses_to_overwrite_any_nonempty_numbered_run_file(tmp_path, monkeypatch):
    existing = tmp_path / "independent-02.jsonl"
    existing.write_text("existing\n", encoding="utf-8")
    monkeypatch.setattr(
        runner,
        "campaign",
        lambda **_kwargs: pytest.fail("preflight must happen before collection"),
    )

    with pytest.raises(FileExistsError, match="independent-02.jsonl"):
        runner.run_independent_campaigns(runs=3, output_dir=tmp_path)


@pytest.mark.parametrize("runs", [0, -1, 1.5, True])
def test_rejects_invalid_run_count(tmp_path, runs):
    with pytest.raises(ValueError, match="positive integer"):
        runner.run_independent_campaigns(runs=runs, output_dir=tmp_path)


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"degraded_latency_ms": -1}, "latency"),
        ({"degraded_error_rate_pct": 101}, "error rate"),
        ({"degraded_error_rate_pct": float("nan")}, "error rate"),
    ],
)
def test_rejects_invalid_fault_profile_before_collection(tmp_path, monkeypatch, settings, message):
    monkeypatch.setattr(
        runner,
        "campaign",
        lambda **_kwargs: pytest.fail("invalid settings must be rejected before collection"),
    )
    with pytest.raises(ValueError, match=message):
        runner.run_independent_campaigns(runs=2, output_dir=tmp_path, **settings)


def test_campaign_failure_identifies_run_and_stops_later_runs(tmp_path, monkeypatch):
    calls = []

    def fail_second(**kwargs):
        calls.append(kwargs["output"].name)
        if len(calls) == 2:
            raise RuntimeError("service stopped")
        kwargs["output"].write_text("partial run\n", encoding="utf-8")
        return valid_inventory()

    monkeypatch.setattr(runner, "campaign", fail_second)
    with pytest.raises(runner.CampaignRunError, match=r"run 2/4 failed.*independent-02.*service stopped"):
        runner.run_independent_campaigns(runs=4, output_dir=tmp_path)

    assert calls == ["independent-01.jsonl", "independent-02.jsonl"]
