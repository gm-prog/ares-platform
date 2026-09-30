from pydantic import BaseModel, Field
from typing import List


FEATURE_ORDER = (
    "avg_latency_ms",
    "error_rate_pct",
)


class MetricVectorPayload(BaseModel):
    avg_latency_ms: float = Field(..., ge=0.0, description="Average response latency in ms")
    error_rate_pct: float = Field(..., ge=0.0, le=100.0, description="Error rate percentage")

    model_config = {"extra": "forbid"}

    def to_vector(self) -> List[float]:
        values = self.model_dump()
        return [values[feature] for feature in FEATURE_ORDER]


class FeatureLosses(BaseModel):
    avg_latency_ms: float
    error_rate_pct: float


class AnomalyResponse(BaseModel):
    # Backwards-compatible fields
    reconstruction_loss: float
    threshold: float
    # New/required fields
    anomaly_score: float
    is_anomaly: bool
    root_cause: str
    feature_losses: FeatureLosses
