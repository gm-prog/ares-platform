"""Deterministic, model-agnostic alert lifecycle policy for offline evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import math
from typing import Sequence


class DecisionVerdict(str, Enum):
    NORMAL = "NORMAL"
    ANOMALOUS = "ANOMALOUS"
    UNKNOWN = "UNKNOWN"


class AlertState(str, Enum):
    INACTIVE = "INACTIVE"
    PENDING = "PENDING"
    ALERTING = "ALERTING"
    RECOVERING = "RECOVERING"


@dataclass(frozen=True)
class AlertPolicyConfig:
    trigger_consecutive_windows: int = 2
    recovery_consecutive_windows: int = 2

    def __post_init__(self) -> None:
        if type(self.trigger_consecutive_windows) is not int or self.trigger_consecutive_windows < 1:
            raise ValueError("trigger_consecutive_windows must be a positive integer")
        if type(self.recovery_consecutive_windows) is not int or self.recovery_consecutive_windows < 1:
            raise ValueError("recovery_consecutive_windows must be a positive integer")


@dataclass(frozen=True)
class DetectorDecision:
    """One already-computed detector decision; UNKNOWN is never assumed normal."""

    timestamp: datetime
    method: str
    source: str
    verdict: DecisionVerdict
    score: float | None = None
    threshold: float | None = None

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("decision timestamps must include a timezone")
        if not self.method or not self.source:
            raise ValueError("decision method and source must be non-empty")
        if not isinstance(self.verdict, DecisionVerdict):
            raise ValueError("verdict must be a DecisionVerdict")
        if self.verdict is not DecisionVerdict.UNKNOWN and (
            self.score is None or self.threshold is None
        ):
            raise ValueError("missing score or threshold requires an UNKNOWN verdict")
        for name, value in (("score", self.score), ("threshold", self.threshold)):
            if value is not None and not math.isfinite(value):
                raise ValueError(f"decision {name} must be finite when provided")


@dataclass(frozen=True)
class AlertEpisode:
    method: str
    source: str
    start_timestamp: datetime
    end_timestamp: datetime | None
    duration_windows: int
    trigger_observations: tuple[datetime, ...]
    recovery_observations: tuple[datetime, ...]


@dataclass(frozen=True)
class PolicyResult:
    states: tuple[AlertState, ...]
    episodes: tuple[AlertEpisode, ...]


def evaluate_alert_policy(
    decisions: Sequence[DetectorDecision],
    config: AlertPolicyConfig = AlertPolicyConfig(),
) -> PolicyResult:
    """Evaluate one chronological stream; all state is local to this call.

    UNKNOWN cancels a pending trigger. While alerting, it preserves the alert and
    clears consecutive recovery evidence so missing data cannot look healthy.
    """
    states: list[AlertState] = []
    episodes: list[AlertEpisode] = []
    pending: list[DetectorDecision] = []
    trigger_start_index: int | None = None
    trigger_observations: tuple[datetime, ...] = ()
    recovery: list[datetime] = []
    alert_start_index: int | None = None
    active_source = ""
    active_method = ""
    state = AlertState.INACTIVE

    for index, decision in enumerate(decisions):
        if index and decision.timestamp < decisions[index - 1].timestamp:
            raise ValueError("decisions must be ordered chronologically")

        if state in (AlertState.INACTIVE, AlertState.PENDING):
            if decision.verdict is DecisionVerdict.ANOMALOUS:
                if not pending:
                    trigger_start_index = index
                pending.append(decision)
                if len(pending) >= config.trigger_consecutive_windows:
                    state = AlertState.ALERTING
                    alert_start_index = index
                    trigger_observations = tuple(item.timestamp for item in pending)
                    active_method = pending[0].method
                    active_source = pending[0].source
                    pending.clear()
                    recovery.clear()
                else:
                    state = AlertState.PENDING
            else:
                # NORMAL or UNKNOWN breaks a consecutive anomaly run.
                pending.clear()
                trigger_start_index = None
                state = AlertState.INACTIVE
        else:
            if decision.verdict is DecisionVerdict.NORMAL:
                recovery.append(decision.timestamp)
                if len(recovery) >= config.recovery_consecutive_windows:
                    assert alert_start_index is not None
                    episodes.append(AlertEpisode(
                        method=active_method,
                        source=active_source,
                        start_timestamp=decisions[trigger_start_index].timestamp
                        if trigger_start_index is not None else trigger_observations[0],
                        end_timestamp=decision.timestamp,
                        duration_windows=index - trigger_start_index + 1
                        if trigger_start_index is not None else index - alert_start_index + 1,
                        trigger_observations=trigger_observations,
                        recovery_observations=tuple(recovery),
                    ))
                    state = AlertState.INACTIVE
                    pending.clear()
                    trigger_start_index = None
                    trigger_observations = ()
                    recovery.clear()
                    alert_start_index = None
                    active_source = ""
                    active_method = ""
                else:
                    state = AlertState.RECOVERING
            elif decision.verdict is DecisionVerdict.ANOMALOUS:
                recovery.clear()
                state = AlertState.ALERTING
            else:
                recovery.clear()
                state = AlertState.ALERTING
        states.append(state)

    if alert_start_index is not None:
        assert trigger_start_index is not None
        episodes.append(AlertEpisode(
            method=active_method,
            source=active_source,
            start_timestamp=decisions[trigger_start_index].timestamp,
            end_timestamp=None,
            duration_windows=len(decisions) - trigger_start_index,
            trigger_observations=trigger_observations,
            recovery_observations=tuple(recovery),
        ))
    return PolicyResult(tuple(states), tuple(episodes))
