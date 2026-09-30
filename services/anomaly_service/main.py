from fastapi import FastAPI, HTTPException, status
from collections import deque
import statistics
from typing import Dict, Any

from services.anomaly_service.schemas import MetricVectorPayload, AnomalyResponse
from services.anomaly_service.model import AnomalyDetector

import torch

app = FastAPI(
    title="ARES Platform - ML Anomaly Detection Service",
    version="0.1.0"
)

# Rolling baseline of recent reconstruction losses (normalized units)
baseline_losses: deque = deque(maxlen=1000)

# Detector instance (model weights assumed pre-loaded elsewhere)
detector = AnomalyDetector(input_dim=4, threshold=0.15)


def calculate_dynamic_threshold(current_loss: float) -> float:
    """Calculate dynamic threshold using rolling mean + 3*std.

    Keeps a baseline of recent non-anomalous losses in `baseline_losses`.
    Only appends `current_loss` if it's below the computed threshold to avoid
    contaminating the baseline with anomalies. During warm-up (fewer than 50
    samples) returns a fallback threshold of 0.5.
    """
    FALLBACK_THRESHOLD: float = 0.5

    if len(baseline_losses) < 50:
        # Warm-up phase; only append if below fallback to build baseline
        if current_loss < FALLBACK_THRESHOLD:
            baseline_losses.append(current_loss)
        return FALLBACK_THRESHOLD

    mu: float = statistics.mean(baseline_losses)
    sigma: float = statistics.pstdev(baseline_losses)
    threshold: float = mu + 3.0 * sigma

    # Append only if current_loss is below threshold
    if current_loss < threshold:
        baseline_losses.append(current_loss)

    return threshold

@app.get("/healthz", status_code=status.HTTP_200_OK)
def health_check():
    return {"status": "healthy", "service": "anomaly_service"}

@app.post("/api/v1/detect", response_model=AnomalyResponse, status_code=status.HTTP_200_OK)
def detect_anomaly(payload: MetricVectorPayload):
    try:
        vector = payload.to_vector()

        tensor_in = torch.tensor([vector], dtype=torch.float32)
        with torch.no_grad():
            reconstructed = detector.model(tensor_in)

            # Per-feature squared error
            loss_per_feature = (tensor_in - reconstructed) ** 2
            losses = [float(x) for x in loss_per_feature[0].tolist()]

        # Map losses to named features (note: indices align with MetricVectorPayload.to_vector)
        feature_losses: Dict[str, float] = {
            "cpu_usage_pct": losses[0],
            "latency_ms": losses[1],
            "error_rate_pct": losses[2]
        }

        # Root cause is the feature with the largest individual loss
        root_cause: str = max(feature_losses, key=lambda k: feature_losses[k])

        overall_loss: float = sum(losses) / len(losses)

        # Dynamic thresholding
        threshold: float = calculate_dynamic_threshold(overall_loss)
        is_anomaly: bool = overall_loss > threshold

        anomaly_score: float = round(min(overall_loss / threshold, 1.0) if threshold > 0 else 1.0, 4)

        return {
            "reconstruction_loss": round(overall_loss, 6),
            "threshold": round(threshold, 6),
            "anomaly_score": anomaly_score,
            "is_anomaly": is_anomaly,
            "root_cause": root_cause,
            "feature_losses": feature_losses
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Inference error: {str(e)}"
        )
