"""Small, persistable transformations for the frozen detector feature pair."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import math
import statistics
from typing import Any

from services.anomaly_service.schemas import FEATURE_ORDER, MetricVectorPayload


@dataclass(frozen=True)
class DetectorNormalization:
    """Fit latency from normal rows; scale error rate by its fixed domain."""

    latency_mean_ms: float
    latency_population_sd_ms: float

    ERROR_RATE_DIVISOR = 100.0
    FORMAT_VERSION = 1

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.latency_mean_ms)
            or not math.isfinite(self.latency_population_sd_ms)
            or self.latency_population_sd_ms <= 0
        ):
            raise ValueError("latency mean must be finite and population SD must be positive")

    @classmethod
    def fit_normal_vectors(
        cls, vectors: Iterable[Sequence[float]]
    ) -> DetectorNormalization:
        """Fit latency parameters from vectors already selected as normal."""
        validated = [_validated_vector(vector) for vector in vectors]
        if len(validated) < 2:
            raise ValueError("at least two explicit normal vectors are required")
        latencies = [vector[0] for vector in validated]
        mean = statistics.fmean(latencies)
        scale = statistics.pstdev(latencies)
        if not math.isfinite(mean) or not math.isfinite(scale) or scale <= 0:
            raise ValueError("normal latency must have finite, nonzero variation")
        return cls(latency_mean_ms=mean, latency_population_sd_ms=scale)

    def transform_vector(self, vector: Sequence[float]) -> list[float]:
        """Transform in FEATURE_ORDER with the same operation for fit and serve."""
        latency, error_rate = _validated_vector(vector)
        transformed = [
            (latency - self.latency_mean_ms) / self.latency_population_sd_ms,
            error_rate / self.ERROR_RATE_DIVISOR,
        ]
        if not all(math.isfinite(value) for value in transformed):
            raise ValueError("transformed detector features must be finite")
        return transformed

    def to_dict(self) -> dict[str, Any]:
        """Return JSON-ready parameters to store alongside future model weights."""
        return {
            "format_version": self.FORMAT_VERSION,
            "feature_order": list(FEATURE_ORDER),
            "avg_latency_ms": {
                "mean": self.latency_mean_ms,
                "population_sd": self.latency_population_sd_ms,
            },
            "error_rate_pct": {"divisor": self.ERROR_RATE_DIVISOR},
        }

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> DetectorNormalization:
        if not isinstance(values, dict):
            raise ValueError("normalization parameters must be a JSON object")
        if values.get("format_version") != cls.FORMAT_VERSION:
            raise ValueError("unsupported detector normalization format version")
        if values.get("feature_order") != list(FEATURE_ORDER):
            raise ValueError("normalization feature order does not match detector contract")
        error_parameters = values.get("error_rate_pct")
        if not isinstance(error_parameters, dict) or error_parameters.get("divisor") != cls.ERROR_RATE_DIVISOR:
            raise ValueError("error-rate normalization must use its [0, 100] domain")
        latency_parameters = values.get("avg_latency_ms")
        if not isinstance(latency_parameters, dict):
            raise ValueError("latency normalization parameters are required")
        try:
            mean = float(latency_parameters["mean"])
            scale = float(latency_parameters["population_sd"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("invalid latency normalization parameters") from exc
        if not math.isfinite(mean) or not math.isfinite(scale) or scale <= 0:
            raise ValueError("latency mean and scale must be finite with positive scale")
        return cls(mean, scale)


def _validated_vector(vector: Sequence[float]) -> tuple[float, float]:
    if len(vector) != len(FEATURE_ORDER):
        raise ValueError(f"expected {len(FEATURE_ORDER)} detector features")
    try:
        payload = MetricVectorPayload.model_validate(
            dict(zip(FEATURE_ORDER, vector, strict=True))
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid detector feature vector: {exc}") from exc
    values = tuple(payload.to_vector())
    if not all(math.isfinite(value) for value in values):
        raise ValueError("detector features must be finite")
    return values
