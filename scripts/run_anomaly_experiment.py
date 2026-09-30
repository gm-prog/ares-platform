"""Run ARES's first deterministic real-data autoencoder experiment."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any, Sequence

import torch
from torch import nn

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.payment_telemetry import load_observations_detailed  # noqa: E402
from services.anomaly_service.normalization import DetectorNormalization  # noqa: E402
from services.anomaly_service.schemas import FEATURE_ORDER  # noqa: E402

DEFAULT_CANDIDATE = PROJECT_ROOT / "data/telemetry/training/normal-candidate.jsonl"
DEFAULT_OUTPUT = PROJECT_ROOT / "data/telemetry/training/phase-0.11"
SEED = 42
EPOCHS = 500
LEARNING_RATE = 0.01


class ExperimentAutoencoder(nn.Module):
    """The single experiment candidate: 2 → 4 → 1 → 4 → 2."""

    def __init__(self) -> None:
        super().__init__()
        self.encoder = nn.Sequential(nn.Linear(2, 4), nn.ReLU(), nn.Linear(4, 1), nn.ReLU())
        self.decoder = nn.Sequential(nn.Linear(1, 4), nn.ReLU(), nn.Linear(4, 2))

    def forward(self, values: torch.Tensor) -> torch.Tensor:
        return self.decoder(self.encoder(values))


@dataclass(frozen=True)
class Candidate:
    timestamp: datetime
    source: str
    line_number: int
    raw: tuple[float, float]


def _utc(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("timestamps must include a timezone")
    return timestamp.astimezone(timezone.utc)


def load_candidates(path: Path) -> list[Candidate]:
    """Load and provenance-check the normal-only prepared candidate JSONL."""
    candidates = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            item = json.loads(line)
            source = Path(item["source"])
            if not source.is_absolute():
                source = PROJECT_ROOT / source
            source = source.resolve()
            source_rows, issues, _ = load_observations_detailed(source)
            if issues:
                raise ValueError(f"invalid source telemetry {source}: {issues[0]}")
            source_line = int(item["line_number"])
            match = next((row.observation for row in source_rows if row.line_number == source_line), None)
            if match is None or match.experiment_phase != "normal":
                raise ValueError(f"candidate {path}:{line_number} is not an explicit normal source row")
            raw = tuple(float(value) for value in item["features"])
            if len(raw) != len(FEATURE_ORDER) or not all(math.isfinite(v) for v in raw):
                raise ValueError(f"invalid candidate feature vector at {path}:{line_number}")
            if _utc(item["timestamp"]) != match.timestamp.astimezone(timezone.utc):
                raise ValueError(f"candidate timestamp provenance mismatch at {path}:{line_number}")
            expected = (match.avg_latency_ms, match.error_rate_pct)
            if raw != expected:
                raise ValueError(f"candidate feature provenance mismatch at {path}:{line_number}")
            candidates.append(Candidate(_utc(item["timestamp"]), source.as_posix(), source_line, raw))
    candidates.sort(key=lambda row: (row.timestamp, row.source, row.line_number))
    if len(candidates) < 5:
        raise ValueError("at least five explicit normal candidates are required for an 80/20 split")
    return candidates


def chronological_split(rows: Sequence[Candidate]) -> tuple[list[Candidate], list[Candidate]]:
    """Use earliest floor(80%) rows for training and latest rows for holdout."""
    split_at = math.floor(len(rows) * 0.8)
    if split_at < 2 or split_at >= len(rows):
        raise ValueError("chronological split must leave at least two train rows and one holdout")
    ordered = sorted(rows, key=lambda row: (row.timestamp, row.source, row.line_number))
    return ordered[:split_at], ordered[split_at:]


def load_degraded(paths: Sequence[Path]) -> list[Candidate]:
    rows: list[Candidate] = []
    for path in sorted((item.resolve() for item in paths), key=lambda item: item.as_posix()):
        loaded, issues, _ = load_observations_detailed(path)
        if issues:
            raise ValueError(f"invalid telemetry in {path}: {issues[0]}")
        for item in loaded:
            observation = item.observation
            if observation.experiment_phase != "degraded":
                continue
            rows.append(Candidate(
                observation.timestamp.astimezone(timezone.utc), path.as_posix(), item.line_number,
                (observation.avg_latency_ms, observation.error_rate_pct),
            ))
    return sorted(rows, key=lambda row: (row.timestamp, row.source, row.line_number))


def normalized_vectors(rows: Sequence[Candidate], normalization: DetectorNormalization) -> list[list[float]]:
    return [normalization.transform_vector(row.raw) for row in rows]


def train_autoencoder(
    vectors: Sequence[Sequence[float]], *, seed: int = SEED, epochs: int = EPOCHS,
    learning_rate: float = LEARNING_RATE,
) -> ExperimentAutoencoder:
    """Train one CPU full-batch model with fixed seed and Adam/MSE."""
    if len(vectors) < 2 or epochs < 1 or learning_rate <= 0:
        raise ValueError("training needs at least two vectors, positive epochs, and learning rate")
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    model = ExperimentAutoencoder()
    model.train()
    tensor = torch.tensor(vectors, dtype=torch.float32)
    optimizer = torch.optim.Adam(model.parameters(), lr=learning_rate)
    criterion = nn.MSELoss()
    for _ in range(epochs):
        optimizer.zero_grad()
        loss = criterion(model(tensor), tensor)
        loss.backward()
        optimizer.step()
    model.eval()
    return model


def autoencoder_errors(model: ExperimentAutoencoder, vectors: Sequence[Sequence[float]]) -> list[float]:
    if not vectors:
        return []
    tensor = torch.tensor(vectors, dtype=torch.float32)
    with torch.no_grad():
        reconstructed = model(tensor)
        return torch.mean((tensor - reconstructed) ** 2, dim=1).tolist()


def mean_baseline_errors(
    training_vectors: Sequence[Sequence[float]], evaluation_vectors: Sequence[Sequence[float]]
) -> list[float]:
    if not training_vectors:
        raise ValueError("baseline requires training vectors")
    mean_vector = [statistics.fmean(vector[index] for vector in training_vectors) for index in range(2)]
    return [statistics.fmean((vector[i] - mean_vector[i]) ** 2 for i in range(2)) for vector in evaluation_vectors]


def training_threshold(errors: Sequence[float]) -> float:
    if not errors or not all(math.isfinite(value) for value in errors):
        raise ValueError("threshold requires finite training reconstruction errors")
    return statistics.fmean(errors) + 3.0 * statistics.pstdev(errors)


def distribution(values: Sequence[float]) -> dict[str, float | int | None]:
    return {
        "n": len(values), "min": min(values) if values else None, "max": max(values) if values else None,
        "mean": statistics.fmean(values) if values else None,
        "median": statistics.median(values) if values else None,
        "population_sd": statistics.pstdev(values) if len(values) > 1 else (0.0 if values else None),
    }


def evaluate(threshold: float, normal_errors: Sequence[float], degraded_errors: Sequence[float]) -> dict[str, Any]:
    fp = sum(error > threshold for error in normal_errors)
    tp = sum(error > threshold for error in degraded_errors)
    tn = len(normal_errors) - fp
    fn = len(degraded_errors) - tp
    return {
        "threshold": threshold, "held_out_normal": distribution(normal_errors),
        "degraded": distribution(degraded_errors), "false_positives": fp,
        "false_negatives": fn, "true_positives": tp, "true_negatives": tn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
    }


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def run_experiment(candidate_path: Path, telemetry_paths: Sequence[Path], output_dir: Path) -> dict[str, Any]:
    rows = load_candidates(candidate_path)
    train_rows, holdout_rows = chronological_split(rows)
    degraded_rows = load_degraded(telemetry_paths)
    normalization = DetectorNormalization.fit_normal_vectors([row.raw for row in train_rows])
    train_vectors = normalized_vectors(train_rows, normalization)
    holdout_vectors = normalized_vectors(holdout_rows, normalization)
    degraded_vectors = normalized_vectors(degraded_rows, normalization)

    model = train_autoencoder(train_vectors)
    ae_train = autoencoder_errors(model, train_vectors)
    ae_threshold = training_threshold(ae_train)
    ae_eval = evaluate(ae_threshold, autoencoder_errors(model, holdout_vectors), autoencoder_errors(model, degraded_vectors))
    ae_eval["training_errors"] = distribution(ae_train)

    baseline_train = mean_baseline_errors(train_vectors, train_vectors)
    baseline_threshold = training_threshold(baseline_train)
    baseline_eval = evaluate(baseline_threshold, mean_baseline_errors(train_vectors, holdout_vectors), mean_baseline_errors(train_vectors, degraded_vectors))
    baseline_eval["training_errors"] = distribution(baseline_train)

    all_sources = sorted({Path(row.source) for row in rows + degraded_rows}, key=lambda path: path.as_posix())
    source_identity = [{"path": path.as_posix(), "sha256": sha256(path)} for path in all_sources]
    metadata = {
        "experiment": "ARES Phase 0.11 first real anomaly model experiment",
        "feature_order": list(FEATURE_ORDER), "normalization": normalization.to_dict(),
        "split": {"method": "chronological 80/20", "rounding": "floor for training count",
                  "training_rows": len(train_rows), "held_out_normal_rows": len(holdout_rows),
                  "training_time_range_utc": [train_rows[0].timestamp.isoformat(), train_rows[-1].timestamp.isoformat()],
                  "held_out_time_range_utc": [holdout_rows[0].timestamp.isoformat(), holdout_rows[-1].timestamp.isoformat()]},
        "degraded_rows": len(degraded_rows), "architecture": [2, 4, 1, 4, 2], "latent_dimension": 1,
        "training": {"seed": SEED, "epochs": EPOCHS, "optimizer": "Adam", "learning_rate": LEARNING_RATE,
                     "loss": "mean squared error", "batching": "full batch", "device": "CPU"},
        "source_dataset": {"candidate": {"path": candidate_path.resolve().as_posix(), "sha256": sha256(candidate_path)},
                           "telemetry": source_identity},
        "autoencoder": ae_eval, "mean_baseline": baseline_eval,
    }
    weights = {name: tensor.detach().cpu().tolist() for name, tensor in sorted(model.state_dict().items())}
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(output_dir / "weights.json", {"architecture": [2, 4, 1, 4, 2], "state_dict": weights})
    _write_json(output_dir / "experiment.json", metadata)
    return metadata


def render_markdown(result: dict[str, Any]) -> str:
    split = result["split"]
    ae = result["autoencoder"]
    baseline = result["mean_baseline"]
    # Selection is deliberately evidence-based and conservative for this small cohort.
    ae_strictly_better = (
        ae["true_positives"] >= baseline["true_positives"]
        and ae["false_positives"] <= baseline["false_positives"]
        and (ae["true_positives"] > baseline["true_positives"]
             or ae["false_positives"] < baseline["false_positives"])
    )
    same_observed_classification = (
        ae["true_positives"] == baseline["true_positives"]
        and ae["false_positives"] == baseline["false_positives"]
    )
    if split["held_out_normal_rows"] >= 5 and result["degraded_rows"] >= 5 and ae_strictly_better:
        decision = "AUTOENCODER JUSTIFIED"
        rationale = "The autoencoder improves the observed held-out/degraded tradeoff over the mean-vector baseline; this warrants only a further prototype experiment."
    elif same_observed_classification:
        decision = "AUTOENCODER NOT JUSTIFIED"
        rationale = "On this sample the mean-vector baseline matches the autoencoder's held-out normal and degraded classifications, so the learned model shows no demonstrated detection benefit over the trivial baseline."
    else:
        decision = "EVIDENCE INCONCLUSIVE"
        rationale = "The small chronological holdout and controlled degraded sample do not provide sufficient evidence of a stable advantage over the mean-vector baseline."
    return "\n".join([
        "# ARES Phase 0.11 - First Real Anomaly Model Experiment", "",
        "> Prototype evidence only. This small local experiment does not establish production performance or generalization.", "",
        "## Dataset", "", f"- Explicit normal candidates: {split['training_rows'] + split['held_out_normal_rows']}",
        f"- Training normals: {split['training_rows']}", f"- Held-out normals: {split['held_out_normal_rows']}",
        f"- Explicit degraded rows: {result['degraded_rows']}",
        f"- Training timestamps (UTC): {split['training_time_range_utc'][0]} to {split['training_time_range_utc'][1]}",
        f"- Held-out timestamps (UTC): {split['held_out_time_range_utc'][0]} to {split['held_out_time_range_utc'][1]}", "",
        "## Normalization", "", f"- Training-only latency mean: {result['normalization']['avg_latency_ms']['mean']:.12g} ms",
        f"- Training-only latency population SD: {result['normalization']['avg_latency_ms']['population_sd']:.12g} ms",
        "- Error-rate divisor: 100", "- Fit source: chronological training normals only; held-out and degraded rows were not used.", "",
        "## Model and training", "", "- Architecture: `2 -> 4 -> 1 -> 4 -> 2` (latent dimension 1)",
        f"- Seed: {result['training']['seed']}; epochs: {result['training']['epochs']}; optimizer: {result['training']['optimizer']}; learning rate: {result['training']['learning_rate']}; loss: {result['training']['loss']}.",
        "- Threshold for each method: training reconstruction-error mean + 3 x population SD.", "",
        "## Results", "", "| Method | Training error (mean; range) | Threshold | Held-out normal error (mean; range) | Degraded error (mean; range) | FP | FN | TP | TN | Precision | Recall |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        _result_row("Autoencoder", ae), _result_row("Mean-vector baseline", baseline), "",
        "## Decision", "", f"**{decision}.** {rationale}", "",
        "The data is small, observations are from local controlled experiments, and the degraded cohort reflects injected faults. No statistical significance or production accuracy is claimed. The live API remains not ready; these experimental weights are not deployed.", "",
        "Reproducibility artifacts (ignored local files): `data/telemetry/training/phase-0.11/experiment.json` and `weights.json`.",
    ]) + "\n"


def _fmt_dist(dist: dict[str, Any]) -> str:
    return f"{dist['mean']:.6g} [{dist['min']:.6g}, {dist['max']:.6g}]" if dist["n"] else "n/a"


def _result_row(name: str, result: dict[str, Any]) -> str:
    return (f"| {name} | {_fmt_dist(result['training_errors'])} | {result['threshold']:.6g} | "
            f"{_fmt_dist(result['held_out_normal'])} | {_fmt_dist(result['degraded'])} | "
            f"{result['false_positives']} | {result['false_negatives']} | {result['true_positives']} | {result['true_negatives']} | "
            f"{_fmt_metric(result['precision'])} | {_fmt_metric(result['recall'])} |")


def _fmt_metric(value: float | None) -> str:
    return "undefined" if value is None else f"{value:.4f}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=DEFAULT_CANDIDATE)
    parser.add_argument("--telemetry", type=Path, nargs="+", default=sorted((PROJECT_ROOT / "data/telemetry").glob("*.jsonl")))
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, default=PROJECT_ROOT / "docs/phase-0.11-model-experiment.md")
    args = parser.parse_args()
    result = run_experiment(args.candidate, args.telemetry, args.output_dir)
    report = render_markdown(result)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report, encoding="utf-8", newline="\n")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
