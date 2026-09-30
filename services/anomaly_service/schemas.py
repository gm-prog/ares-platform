from pydantic import BaseModel, Field
from typing import List


FEATURE_ORDER = (
    "cpu_usage_pct",
    "latency_ms",
    "error_rate_pct",
    "packet_loss_pct",
)


class MetricVectorPayload(BaseModel):
    cpu_usage_pct: float = Field(..., ge=0.0, le=100.0, description="CPU usage percentage")
    latency_ms: float = Field(..., ge=0.0, description="Average response latency in ms")
    error_rate_pct: float = Field(..., ge=0.0, le=100.0, description="Error rate percentage")
    packet_loss_pct: float = Field(..., ge=0.0, le=100.0, description="Network packet loss percentage")

    model_config = {"extra": "forbid"}

    def to_vector(self) -> List[float]:
        values = self.model_dump()
        normalized = []
        for feature in FEATURE_ORDER:
            value = values[feature]
            if feature == "latency_ms":
                normalized.append(min(value / 1000.0, 1.0))
            else:
                normalized.append(value / 100.0)
        return normalized


class FeatureLosses(BaseModel):
    cpu_usage_pct: float
    latency_ms: float
    error_rate_pct: float
    packet_loss_pct: float


class AnomalyResponse(BaseModel):
    # Backwards-compatible fields
    reconstruction_loss: float
    threshold: float
    # New/required fields
    anomaly_score: float
    is_anomaly: bool
    root_cause: str
    feature_losses: FeatureLosses
