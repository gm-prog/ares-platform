import torch
import torch.nn as nn
from collections import deque
import statistics
from typing import Deque

from services.anomaly_service.schemas import (
    FEATURE_ORDER,
    AnomalyResponse,
    FeatureLosses,
    MetricVectorPayload,
)
from services.anomaly_service.normalization import DetectorNormalization

class DetectorNotReadyError(RuntimeError):
    """Raised when inference is requested before trained weights are available."""


class MetricAutoencoder(nn.Module):
    def __init__(self, input_dim: int = 2, latent_dim: int = 2):
        super().__init__()
        self.encoder = nn.Sequential(
            nn.Linear(input_dim, 8),
            nn.ReLU(),
            nn.Linear(8, latent_dim),
            nn.ReLU()
        )
        self.decoder = nn.Sequential(
            nn.Linear(latent_dim, 8),
            nn.ReLU(),
            nn.Linear(8, input_dim)
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        latent = self.encoder(x)
        return self.decoder(latent)

class AnomalyDetector:
    WARMUP_SAMPLES = 50
    FALLBACK_THRESHOLD = 0.5

    def __init__(self, input_dim: int = len(FEATURE_ORDER)):
        self.model = MetricAutoencoder(input_dim=input_dim)
        self.model.eval()
        # No trained weights are available in this prototype baseline.
        self.is_ready = False
        self.normalization: DetectorNormalization | None = None
        self.criterion = nn.MSELoss(reduction='none')
        # Prototype state is process-local and resets when this process restarts.
        self.baseline_losses: Deque[float] = deque(maxlen=1000)

    def calculate_dynamic_threshold(self) -> float:
        """Return a threshold from current state without changing the baseline."""
        if len(self.baseline_losses) < self.WARMUP_SAMPLES:
            return self.FALLBACK_THRESHOLD

        mean_loss = statistics.mean(self.baseline_losses)
        standard_deviation = statistics.pstdev(self.baseline_losses)
        return mean_loss + 3.0 * standard_deviation

    def reset_baseline(self) -> None:
        """Clear process-local baseline state."""
        self.baseline_losses.clear()

    def detect(self, payload: MetricVectorPayload) -> AnomalyResponse:
        if not self.is_ready or self.normalization is None:
            raise DetectorNotReadyError("detector weights or normalization parameters are unavailable")

        vector = self.normalization.transform_vector(payload.to_vector())
        tensor_in = torch.tensor([vector], dtype=torch.float32)
        with torch.no_grad():
            reconstructed = self.model(tensor_in)
            loss_per_feature = self.criterion(tensor_in, reconstructed)[0]
            losses = [float(loss) for loss in loss_per_feature.tolist()]

        named_losses = dict(zip(FEATURE_ORDER, losses, strict=True))
        overall_loss = sum(losses) / len(losses)
        threshold = self.calculate_dynamic_threshold()
        is_anomaly = overall_loss > threshold

        # Add only sub-threshold observations so anomalies do not pollute the baseline.
        if overall_loss < threshold:
            self.baseline_losses.append(overall_loss)

        return AnomalyResponse(
            reconstruction_loss=round(overall_loss, 6),
            threshold=round(threshold, 6),
            anomaly_score=round(
                min(overall_loss / threshold, 1.0) if threshold > 0 else 1.0,
                4,
            ),
            is_anomaly=is_anomaly,
            root_cause=max(FEATURE_ORDER, key=named_losses.__getitem__),
            feature_losses=FeatureLosses(**named_losses),
        )
