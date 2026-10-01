"""Deterministic coverage of the model-agnostic alert lifecycle policy."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from services.anomaly_service.detection_policy import (
    AlertPolicyConfig, AlertState, DecisionVerdict, DetectorDecision,
    evaluate_alert_policy,
)


def _stream(*verdicts: DecisionVerdict, method: str = "mean_baseline"):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [
        DetectorDecision(start + timedelta(minutes=index), method, "run.jsonl", verdict,
                         2.0 if verdict is DecisionVerdict.ANOMALOUS else 0.0,
                         1.0 if verdict is not DecisionVerdict.UNKNOWN else None)
        for index, verdict in enumerate(verdicts)
    ]


def test_empty_and_single_decisions():
    assert evaluate_alert_policy([]).states == ()
    for verdict, expected in (
        (DecisionVerdict.NORMAL, AlertState.INACTIVE),
        (DecisionVerdict.ANOMALOUS, AlertState.PENDING),
        (DecisionVerdict.UNKNOWN, AlertState.INACTIVE),
    ):
        result = evaluate_alert_policy(_stream(verdict))
        assert result.states == (expected,)
        assert result.episodes == ()


def test_trigger_requires_consecutive_anomalies():
    normal_anomaly_normal = evaluate_alert_policy(_stream(
        DecisionVerdict.NORMAL, DecisionVerdict.ANOMALOUS, DecisionVerdict.NORMAL,
    ))
    assert normal_anomaly_normal.episodes == ()
    interrupted = evaluate_alert_policy(_stream(
        DecisionVerdict.NORMAL, DecisionVerdict.ANOMALOUS,
        DecisionVerdict.NORMAL, DecisionVerdict.ANOMALOUS,
    ))
    assert interrupted.episodes == ()
    triggered = evaluate_alert_policy(_stream(
        DecisionVerdict.NORMAL, DecisionVerdict.ANOMALOUS, DecisionVerdict.ANOMALOUS,
    ))
    assert triggered.states[-1] is AlertState.ALERTING
    assert len(triggered.episodes) == 1
    episode = triggered.episodes[0]
    assert episode.start_timestamp == datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)
    assert len(episode.trigger_observations) == 2
    assert episode.end_timestamp is None


def test_unknown_cancels_pending_trigger_and_preserves_alert():
    before_alert = evaluate_alert_policy(_stream(
        DecisionVerdict.ANOMALOUS, DecisionVerdict.UNKNOWN,
        DecisionVerdict.ANOMALOUS, DecisionVerdict.ANOMALOUS,
    ))
    assert before_alert.states == (
        AlertState.PENDING, AlertState.INACTIVE, AlertState.PENDING, AlertState.ALERTING,
    )
    during_alert = evaluate_alert_policy(_stream(
        DecisionVerdict.ANOMALOUS, DecisionVerdict.ANOMALOUS,
        DecisionVerdict.UNKNOWN, DecisionVerdict.NORMAL,
    ))
    assert during_alert.states[-2:] == (AlertState.ALERTING, AlertState.RECOVERING)
    assert during_alert.episodes[0].end_timestamp is None
    assert len(during_alert.episodes[0].recovery_observations) == 1


def test_recovery_requires_consecutive_normals_and_anomaly_resets_it():
    result = evaluate_alert_policy(_stream(
        DecisionVerdict.ANOMALOUS, DecisionVerdict.ANOMALOUS,
        DecisionVerdict.NORMAL, DecisionVerdict.ANOMALOUS,
        DecisionVerdict.NORMAL, DecisionVerdict.NORMAL,
    ))
    assert result.states == (
        AlertState.PENDING, AlertState.ALERTING, AlertState.RECOVERING,
        AlertState.ALERTING, AlertState.RECOVERING, AlertState.INACTIVE,
    )
    assert len(result.episodes) == 1
    episode = result.episodes[0]
    assert episode.end_timestamp == _stream(DecisionVerdict.NORMAL)[0].timestamp + timedelta(minutes=5)
    assert len(episode.recovery_observations) == 2
    assert episode.duration_windows == 6
    # Subsequent normals do not close the same episode again.
    assert len(evaluate_alert_policy(_stream(
        DecisionVerdict.ANOMALOUS, DecisionVerdict.ANOMALOUS,
        DecisionVerdict.NORMAL, DecisionVerdict.NORMAL, DecisionVerdict.NORMAL,
    )).episodes) == 1


def test_multiple_episodes_order_and_flap_resistance():
    result = evaluate_alert_policy(_stream(
        DecisionVerdict.ANOMALOUS, DecisionVerdict.ANOMALOUS,
        DecisionVerdict.NORMAL, DecisionVerdict.NORMAL,
        DecisionVerdict.ANOMALOUS, DecisionVerdict.ANOMALOUS,
        DecisionVerdict.NORMAL, DecisionVerdict.NORMAL,
    ))
    assert len(result.episodes) == 2
    assert result.episodes[0].start_timestamp < result.episodes[1].start_timestamp
    alternating = evaluate_alert_policy(_stream(*(
        DecisionVerdict.ANOMALOUS if index % 2 == 0 else DecisionVerdict.NORMAL
        for index in range(12)
    )))
    assert alternating.episodes == ()


def test_configurable_one_and_larger_thresholds():
    one = evaluate_alert_policy(
        _stream(DecisionVerdict.ANOMALOUS, DecisionVerdict.NORMAL),
        AlertPolicyConfig(trigger_consecutive_windows=1, recovery_consecutive_windows=1),
    )
    assert one.states == (AlertState.ALERTING, AlertState.INACTIVE)
    assert len(one.episodes) == 1
    larger = evaluate_alert_policy(
        _stream(DecisionVerdict.ANOMALOUS, DecisionVerdict.ANOMALOUS,
                DecisionVerdict.ANOMALOUS, DecisionVerdict.NORMAL,
                DecisionVerdict.NORMAL, DecisionVerdict.NORMAL),
        AlertPolicyConfig(trigger_consecutive_windows=3, recovery_consecutive_windows=3),
    )
    assert larger.states[-1] is AlertState.INACTIVE
    assert len(larger.episodes[0].trigger_observations) == 3
    assert len(larger.episodes[0].recovery_observations) == 3


@pytest.mark.parametrize("trigger,recovery", [(0, 1), (1, 0), (-1, 2), (True, 1)])
def test_invalid_policy_counts_are_rejected(trigger, recovery):
    with pytest.raises(ValueError):
        AlertPolicyConfig(trigger, recovery)


def test_decisions_must_be_chronological_and_unknown_may_lack_scores():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    unknown = DetectorDecision(start, "autoencoder", "run.jsonl", DecisionVerdict.UNKNOWN)
    assert evaluate_alert_policy([unknown]).states == (AlertState.INACTIVE,)
    unordered = _stream(DecisionVerdict.NORMAL, DecisionVerdict.NORMAL)[::-1]
    with pytest.raises(ValueError, match="ordered chronologically"):
        evaluate_alert_policy(unordered)
    with pytest.raises(ValueError, match="requires an UNKNOWN verdict"):
        DetectorDecision(start, "mean_baseline", "run.jsonl", DecisionVerdict.NORMAL)


def test_policy_configuration_requires_integer_counts():
    with pytest.raises(ValueError, match="positive integer"):
        AlertPolicyConfig(1.5, 2)
