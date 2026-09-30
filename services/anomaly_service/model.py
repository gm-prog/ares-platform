import torch
import torch.nn as nn
from typing import Dict, Any, List

class MetricAutoencoder(nn.Module):
    def __init__(self, input_dim: int = 4, latent_dim: int = 2):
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
    def __init__(self, input_dim: int = 4, threshold: float = 0.15):
        self.model = MetricAutoencoder(input_dim=input_dim)
        self.model.eval()
        self.threshold = threshold
        self.criterion = nn.MSELoss(reduction='none')

    def detect(self, metrics: List[float]) -> Dict[str, Any]:
        tensor_in = torch.tensor([metrics], dtype=torch.float32)
        with torch.no_grad():
            reconstructed = self.model(tensor_in)
            loss_per_feature = self.criterion(reconstructed, tensor_in)
            total_loss = float(torch.mean(loss_per_feature).item())

        is_anomaly = total_loss > self.threshold
        return {
            "is_anomaly": is_anomaly,
            "reconstruction_loss": round(total_loss, 6),
            "threshold": self.threshold,
            "anomaly_score": round(min(total_loss / self.threshold, 1.0) if self.threshold > 0 else 1.0, 4)
        }
