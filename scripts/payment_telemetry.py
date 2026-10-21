"""Collect, persist, and replay payment-service telemetry observations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Callable, Literal

import requests
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.anomaly_service.schemas import MetricVectorPayload  # noqa: E402

try:
    import psutil
except ImportError:  # Host CPU is optional; packet loss is not currently measured.
    psutil = None


class TelemetryObservation(BaseModel):
    """One measured payment traffic window and its detector result, if available."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    service: Literal["payment_service"]
    window_seconds: float = Field(ge=0)
    request_count: int = Field(ge=1)
    error_count: int = Field(ge=0)
    error_rate_pct: float = Field(ge=0, le=100)
    avg_latency_ms: float = Field(ge=0)
    avg_success_latency_ms: float | None = Field(default=None, ge=0)
    avg_error_latency_ms: float | None = Field(default=None, ge=0)
    cpu_usage_pct: float | None = Field(ge=0, le=100)
    packet_loss_pct: float | None = Field(ge=0, le=100)
    fault_latency_ms: float | None = Field(ge=0)
    fault_error_rate_pct: float | None = Field(ge=0, le=100)
    detector_evaluated: bool
    detector_result: dict[str, Any] | None
    detector_skip_reason: str | None
    experiment_phase: Literal["normal", "degraded", "recovery"] | None = None
    # Phase 0.19 open-loop experiment metadata. These describe the workload
    # generator, not the detector input contract, and stay optional so every
    # earlier Phase 0.15/0.17/0.18 JSONL row remains loadable unchanged.
    offered_request_rate_rps: float | None = Field(default=None, gt=0)
    scheduler_mean_lateness_ms: float | None = Field(default=None, ge=0)
    scheduler_max_lateness_ms: float | None = Field(default=None, ge=0)
    # Phase 0.19.2 experiment evidence: persisted so concurrency validity and
    # event-loop stalls are independently auditable from telemetry alone.
    concurrency_saturation_events: int | None = Field(default=None, ge=0)
    event_loop_lag_mean_ms: float | None = Field(default=None, ge=0)
    event_loop_lag_max_ms: float | None = Field(default=None, ge=0)
    # Phase 0.19.3 scheduler-tail diagnostics: separate the deadline wait from
    # event-loop task dispatch. Optional and null by default; experiment
    # diagnostics only, never detector features.
    scheduler_wait_overshoot_mean_ms: float | None = Field(default=None, ge=0)
    scheduler_wait_overshoot_max_ms: float | None = Field(default=None, ge=0)
    scheduler_dispatch_delay_mean_ms: float | None = Field(default=None, ge=0)
    scheduler_dispatch_delay_max_ms: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_counts_and_detector_result(self) -> TelemetryObservation:
        if self.error_count > self.request_count:
            raise ValueError("error_count cannot exceed request_count")
        if self.detector_evaluated != (self.detector_result is not None):
            raise ValueError("detector_result must be present only when evaluated")
        if not self.detector_evaluated and not self.detector_skip_reason:
            raise ValueError("skipped detector observations require a skip reason")
        return self


#: Endpoint that accepts operational observations in the incident service.
INCIDENT_OBSERVATIONS_PATH = "/api/v1/telemetry/observations"

#: Locally recorded fields that are experimental evidence or local
#: representation, never operational state. They are absent from the payload
#: sent to the incident service, and the projection below fails closed if one
#: ever leaks back in.
NON_OPERATIONAL_LOCAL_FIELDS = (
    "timestamp",
    "service",
    "experiment_phase",
    "fault_latency_ms",
    "fault_error_rate_pct",
    "cpu_usage_pct",
    "packet_loss_pct",
    "detector_evaluated",
    "detector_result",
    "detector_skip_reason",
    # Phase 0.19 experiment metadata: workload generator diagnostics, not operational.
    "offered_request_rate_rps",
    "scheduler_mean_lateness_ms",
    "scheduler_max_lateness_ms",
    "concurrency_saturation_events",
    "event_loop_lag_mean_ms",
    "event_loop_lag_max_ms",
    "scheduler_wait_overshoot_mean_ms",
    "scheduler_wait_overshoot_max_ms",
    "scheduler_dispatch_delay_mean_ms",
    "scheduler_dispatch_delay_max_ms",
)


@dataclass(frozen=True)
class IngestionOutcome:
    """Result of one bounded ingestion attempt; one attempt, never a retry loop."""

    attempted: bool
    ok: bool
    status_code: int | None = None
    detail: str | None = None

    def describe(self, observation_id: str | None = None) -> str:
        label = f"observation {observation_id}: " if observation_id else ""
        if not self.attempted:
            return f"{label}ingestion not requested"
        if self.ok:
            return f"{label}ingested into the incident service (HTTP {self.status_code})"
        return f"{label}ingestion failed: {self.detail}"


@dataclass(frozen=True)
class TelemetryLoadIssue:
    line_number: int
    details: str
    missing_fields: tuple[str, ...] = ()
    invalid_numeric_fields: tuple[str, ...] = ()
    non_finite_numeric_fields: tuple[str, ...] = ()

    def __str__(self) -> str:
        return f"line {self.line_number}: {self.details}"


@dataclass(frozen=True)
class LoadedTelemetryRow:
    line_number: int
    observation: TelemetryObservation


def new_run_path(directory: str | Path = "data/telemetry") -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S-%f")
    return Path(directory) / f"run-{stamp}.jsonl"


def read_host_cpu_percent() -> float | None:
    """Read system-wide host CPU utilization, not payment-service CPU."""
    if psutil is None:
        return None
    return float(psutil.cpu_percent(interval=None))


def detector_metrics(
    observation: TelemetryObservation,
) -> tuple[MetricVectorPayload | None, str | None]:
    values = {
        "avg_latency_ms": observation.avg_latency_ms,
        "error_rate_pct": observation.error_rate_pct,
    }
    missing = [name for name, value in values.items() if value is None]
    if missing:
        return None, f"Missing required detector metrics: {', '.join(missing)}"

    try:
        return MetricVectorPayload.model_validate(values), None
    except ValidationError as exc:
        return None, f"Metrics are outside the detector input contract: {exc.errors()[0]['msg']}"


def evaluate_detector(
    observation: TelemetryObservation,
    *,
    anomaly_service_url: str = "http://127.0.0.1:8001",
    requester: Any = requests,
    timeout_seconds: float = 5.0,
) -> TelemetryObservation:
    metrics, skip_reason = detector_metrics(observation)
    if metrics is None:
        observation.detector_evaluated = False
        observation.detector_result = None
        observation.detector_skip_reason = skip_reason
        return observation

    try:
        response = requester.post(
            f"{anomaly_service_url.rstrip('/')}/api/v1/detect",
            json=metrics.model_dump(),
            timeout=timeout_seconds,
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError("detector response must be a JSON object")
    except (requests.RequestException, ValueError) as exc:
        observation.detector_evaluated = False
        observation.detector_result = None
        observation.detector_skip_reason = f"Detector request failed: {exc}"
        return observation

    observation.detector_evaluated = True
    observation.detector_result = result
    observation.detector_skip_reason = None
    return observation


def collect_observation(
    *,
    experiment_phase: Literal["normal", "degraded", "recovery"],
    payment_service_url: str = "http://127.0.0.1:8002",
    anomaly_service_url: str = "http://127.0.0.1:8001",
    request_count: int = 20,
    request_interval_seconds: float = 0.1,
    timeout_seconds: float = 5.0,
    requester: Any = requests,
    cpu_reader: Callable[[], float | None] = read_host_cpu_percent,
) -> TelemetryObservation:
    """Send real payment requests and create one observation for the window."""
    if request_count < 1:
        raise ValueError("request_count must be at least 1")
    if request_interval_seconds < 0:
        raise ValueError("request_interval_seconds cannot be negative")

    payment_url = payment_service_url.rstrip("/")
    anomaly_url = anomaly_service_url.rstrip("/")
    fault_latency_ms = None
    fault_error_rate_pct = None
    try:
        config_response = requester.get(
            f"{payment_url}/api/v1/faults/config", timeout=timeout_seconds
        )
        config_response.raise_for_status()
        config = config_response.json()
        fault_latency_ms = float(config["inject_latency_ms"])
        fault_error_rate_pct = float(config["error_rate_pct"])
    except (requests.RequestException, KeyError, TypeError, ValueError):
        # Traffic can still be measured, while null fault fields mark unknown config.
        pass

    # Prime psutil's interval measurement; the following value covers this window.
    cpu_reader()
    window_started = time.perf_counter()
    request_latencies_ms: list[float] = []
    success_latencies_ms: list[float] = []
    error_latencies_ms: list[float] = []
    errors = 0

    for index in range(request_count):
        started = time.perf_counter()
        succeeded = False
        try:
            response = requester.post(
                f"{payment_url}/api/v1/pay",
                json={"account_id": f"ares-observation-{index}", "amount_usd": 49.99},
                timeout=timeout_seconds,
            )
            succeeded = 200 <= response.status_code < 300
            if not succeeded:
                errors += 1
        except requests.RequestException:
            errors += 1
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            request_latencies_ms.append(elapsed_ms)
            (success_latencies_ms if succeeded else error_latencies_ms).append(elapsed_ms)

        if index + 1 < request_count and request_interval_seconds:
            time.sleep(request_interval_seconds)

    window_seconds = time.perf_counter() - window_started
    cpu_usage_pct = cpu_reader()

    # packet_loss_pct means network-layer packet loss on this collector-to-payment
    # path. HTTP status and request failures cannot measure that, so keep it null.
    observation = TelemetryObservation(
        timestamp=datetime.now(timezone.utc),
        service="payment_service",
        window_seconds=window_seconds,
        request_count=request_count,
        error_count=errors,
        error_rate_pct=(errors / request_count) * 100.0,
        avg_latency_ms=sum(request_latencies_ms) / request_count,
        avg_success_latency_ms=(
            sum(success_latencies_ms) / len(success_latencies_ms)
            if success_latencies_ms
            else None
        ),
        avg_error_latency_ms=(
            sum(error_latencies_ms) / len(error_latencies_ms)
            if error_latencies_ms
            else None
        ),
        cpu_usage_pct=cpu_usage_pct,
        packet_loss_pct=None,
        fault_latency_ms=fault_latency_ms,
        fault_error_rate_pct=fault_error_rate_pct,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="Detector evaluation pending",
        experiment_phase=experiment_phase,
    )

    return evaluate_detector(
        observation,
        anomaly_service_url=anomaly_url,
        requester=requester,
        timeout_seconds=timeout_seconds,
    )


def append_observation(path: str | Path, observation: TelemetryObservation) -> None:
    """Append one validated observation as one JSON Lines record."""
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("a", encoding="utf-8", newline="\n") as output:
        output.write(observation.model_dump_json() + "\n")


def load_observations_detailed(
    path: str | Path,
) -> tuple[list[LoadedTelemetryRow], list[TelemetryLoadIssue], int]:
    """Load schema-valid JSONL rows with structured row issues and blank-line count."""
    rows = []
    issues = []
    blank_lines = 0
    numeric_fields = {
        "window_seconds",
        "request_count",
        "error_count",
        "error_rate_pct",
        "avg_latency_ms",
        "avg_success_latency_ms",
        "avg_error_latency_ms",
        "cpu_usage_pct",
        "packet_loss_pct",
        "fault_latency_ms",
        "fault_error_rate_pct",
        "offered_request_rate_rps",
        "scheduler_mean_lateness_ms",
        "scheduler_max_lateness_ms",
        "concurrency_saturation_events",
        "event_loop_lag_mean_ms",
        "event_loop_lag_max_ms",
        "scheduler_wait_overshoot_mean_ms",
        "scheduler_wait_overshoot_max_ms",
        "scheduler_dispatch_delay_mean_ms",
        "scheduler_dispatch_delay_max_ms",
    }
    with Path(path).open("r", encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            if not line.strip():
                blank_lines += 1
                continue
            try:
                observation = TelemetryObservation.model_validate_json(line)
                rows.append(LoadedTelemetryRow(line_number, observation))
            except ValidationError as exc:
                errors = exc.errors()
                details = []
                missing_fields = set()
                invalid_numeric_fields = set()
                non_finite_numeric_fields = set()
                for error in errors:
                    location = ".".join(str(part) for part in error["loc"])
                    field_name = str(error["loc"][0]) if error["loc"] else ""
                    details.append(f"{location or '<row>'}: {error['msg']}")
                    if error["type"] == "missing" and field_name:
                        missing_fields.add(field_name)
                    if field_name in numeric_fields and error["type"] != "missing":
                        input_value = error.get("input")
                        invalid_numeric_fields.add(field_name)
                        if (
                            isinstance(input_value, (int, float))
                            and not isinstance(input_value, bool)
                            and not math.isfinite(float(input_value))
                        ):
                            non_finite_numeric_fields.add(field_name)
                issues.append(
                    TelemetryLoadIssue(
                        line_number=line_number,
                        details="; ".join(details),
                        missing_fields=tuple(sorted(missing_fields)),
                        invalid_numeric_fields=tuple(sorted(invalid_numeric_fields)),
                        non_finite_numeric_fields=tuple(sorted(non_finite_numeric_fields)),
                    )
                )
    return rows, issues, blank_lines


def load_observations(
    path: str | Path,
) -> tuple[list[TelemetryObservation], list[str]]:
    """Load valid JSONL observations and human-readable line-specific errors."""
    rows, issues, _blank_lines = load_observations_detailed(path)
    return [row.observation for row in rows], [str(issue) for issue in issues]


def replay_observations(
    observations: list[TelemetryObservation],
    *,
    evaluate: bool = False,
    anomaly_service_url: str = "http://127.0.0.1:8001",
    requester: Any = requests,
    timeout_seconds: float = 5.0,
) -> tuple[int, list[str]]:
    """Optionally re-evaluate recorded complete metrics without changing them."""
    reevaluated = 0
    errors = []
    if not evaluate:
        return reevaluated, errors

    for index, observation in enumerate(observations, start=1):
        metrics, reason = detector_metrics(observation)
        if metrics is None:
            errors.append(f"observation {index}: skipped replay: {reason}")
            continue
        try:
            response = requester.post(
                f"{anomaly_service_url.rstrip('/')}/api/v1/detect",
                json=metrics.model_dump(),
                timeout=timeout_seconds,
            )
            response.raise_for_status()
            reevaluated += 1
        except requests.RequestException as exc:
            errors.append(f"observation {index}: replay request failed: {exc}")
    return reevaluated, errors


def operational_payload(
    observation: TelemetryObservation,
    *,
    observation_id: str | None = None,
    source_run: str | None = None,
) -> dict[str, Any]:
    """Operational projection of a local observation: measurements only.

    The local JSONL record is the complete experimental record; this payload is
    the smaller operational subset the incident service accepts. Optional
    fields are omitted rather than sent as nulls, no value is rescaled, and
    experimental evidence stays local.
    """
    payload: dict[str, Any] = {
        "observation_id": observation_id or operational_observation_id(observation),
        "observed_at": observation.timestamp.isoformat(),
        "service_name": observation.service,
        "window_seconds": observation.window_seconds,
        "request_count": observation.request_count,
        "error_count": observation.error_count,
        "error_rate_pct": observation.error_rate_pct,
        "avg_latency_ms": observation.avg_latency_ms,
    }
    for name in ("avg_success_latency_ms", "avg_error_latency_ms"):
        value = getattr(observation, name)
        if value is not None:
            payload[name] = value
    if source_run is not None:
        payload["source_run"] = source_run
    leaked = sorted(set(payload) & set(NON_OPERATIONAL_LOCAL_FIELDS))
    if leaked:
        raise ValueError(
            "operational payload must not contain local or experimental fields: "
            + ", ".join(leaked)
        )
    return payload


def operational_observation_id(observation: TelemetryObservation) -> str:
    """Deterministic identifier derived from the recorded operational values.

    Redelivering the same window therefore maps to the same identifier, which
    lets the incident service treat a redelivery as an explicit no-op instead of
    duplicating state. The identifier carries no filesystem path.
    """
    basis = {
        "service_name": observation.service,
        "observed_at": observation.timestamp.isoformat(),
        "window_seconds": observation.window_seconds,
        "request_count": observation.request_count,
        "error_count": observation.error_count,
        "error_rate_pct": observation.error_rate_pct,
        "avg_latency_ms": observation.avg_latency_ms,
        "avg_success_latency_ms": observation.avg_success_latency_ms,
        "avg_error_latency_ms": observation.avg_error_latency_ms,
    }
    digest = hashlib.sha256(
        json.dumps(basis, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:12]
    stamp = observation.timestamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    return f"{observation.service}.{stamp}.{digest}"


def publish_observation(
    observation: TelemetryObservation,
    *,
    incident_service_url: str,
    observation_id: str | None = None,
    source_run: str | None = None,
    requester: Any = requests,
    timeout_seconds: float = 5.0,
) -> IngestionOutcome:
    """POST one operational observation with a single bounded attempt.

    A failure is reported, never swallowed, and never retried: the local JSONL
    record is already durable and is not modified by ingestion.
    """
    payload = operational_payload(
        observation, observation_id=observation_id, source_run=source_run
    )
    url = f"{incident_service_url.rstrip('/')}{INCIDENT_OBSERVATIONS_PATH}"
    try:
        response = requester.post(url, json=payload, timeout=timeout_seconds)
        response.raise_for_status()
    except requests.RequestException as exc:
        return IngestionOutcome(attempted=True, ok=False, detail=f"{type(exc).__name__}: {exc}")
    return IngestionOutcome(
        attempted=True, ok=True, status_code=getattr(response, "status_code", None)
    )
