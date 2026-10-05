import torch
import torch.nn as nn
from collections import deque
import statistics
from pathlib import Path
from typing import Any, Deque

from services.anomaly_service.artifact import (
    ArtifactError,
    DetectorArtifactManifest,
    RUNTIME_BASELINE_MAX_OBSERVATIONS,
    load_detector_artifact,
)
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
        # Set only by a successful, explicitly configured artifact load.
        self.artifact_manifest: DetectorArtifactManifest | None = None
        self.criterion = nn.MSELoss(reduction='none')
        # Prototype state is process-local and resets when this process restarts.
        self.baseline_losses: Deque[float] = deque(maxlen=RUNTIME_BASELINE_MAX_OBSERVATIONS)

    def load_artifact(
        self,
        *,
        manifest_path: str | Path,
        weights_path: str | Path | None = None,
    ) -> DetectorArtifactManifest:
        """Load an explicitly configured, approved artifact; fail closed.

        Weights are never adopted implicitly: the caller must name the manifest
        (and, optionally, the weights file). A successful load also clears the
        process-local baseline, because losses from another model are not
        comparable. Any validation failure leaves the detector not ready — a
        previously loaded model is discarded rather than kept serving stale
        weights — and the failure is re-raised to the caller.
        """
        try:
            loaded = load_detector_artifact(
                manifest_path=manifest_path,
                weights_path=weights_path,
            )
        except ArtifactError:
            self.reset_artifact()
            raise
        self.model = loaded.model
        self.normalization = loaded.normalization
        self.artifact_manifest = loaded.manifest
        self.reset_baseline()
        self.is_ready = True
        return loaded.manifest

    def reset_artifact(self) -> None:
        """Drop all artifact-dependent state; the detector serves nothing.

        The process-local loss baseline is model-dependent: losses recorded
        against the previous model are not comparable with a fresh one. A reset
        therefore also clears ``baseline_losses`` (reusing ``reset_baseline``),
        so calling ``reset_artifact()`` alone restores the clean state a freshly
        constructed detector has, with no residual observations.
        """
        self.model = MetricAutoencoder(input_dim=len(FEATURE_ORDER))
        self.model.eval()
        self.is_ready = False
        self.normalization = None
        self.artifact_manifest = None
        self.reset_baseline()

    def status(self) -> dict[str, Any]:
        """Readiness plus safe artifact metadata; never exposes file paths."""
        return {
            "ready": bool(self.is_ready),
            "artifact": (
                None
                if self.artifact_manifest is None
                else self.artifact_manifest.safe_metadata()
            ),
        }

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
