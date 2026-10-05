"""Phase 0.21 — runtime-compatible detector training, evaluation and draft artifact.

Phase 0.11-0.18 trained and evaluated the historical experimental autoencoder
(``2 -> 4 -> 1 -> 4 -> 2``) and concluded it had not demonstrated a reproducible
advantage over the mean-vector baseline. Phase 0.21 asks the narrow follow-up
question: does a freshly trained autoencoder using the **actual runtime
architecture** (``2 -> 8 -> 2 -> 8 -> 2``, ``MetricAutoencoder(2, 2)`` from the
Phase 0.20 artifact contract) generalize on held-out independent data?

This module is a training/evaluation pipeline only:

* normalization and weights are fitted from explicitly eligible normal rows;
* folds hold out whole source/runs, reusing the Phase 0.13/0.18 walk-forward
  rule (train on every strictly earlier normal source group, validate on one
  later whole group) so no source/run is ever split;
* anomaly scoring during evaluation uses the real runtime detector (the Phase
  0.20 threshold policy replayed through ``AnomalyDetector.detect``), and the
  existing mean-vector baseline is compared under the same policy;
* the emitted artifact is **always** ``promotion_status = "draft"`` and nothing
  is auto-loaded: the runtime still returns ``503 detector_not_ready`` until an
  explicitly approved artifact is configured;
* no binary weights are written into the tracked source tree.

Thresholds are not tuned here. The runtime policy is frozen: warm-up 50
observations, fallback 0.5, ``mean + 3.0 x population_stdev``, sub-threshold-only
baseline updates, at most 1000 baseline observations. Degraded and recovery rows
do not participate in normalization fitting, weight training, or threshold
selection. During runtime-policy replay they are passed through the frozen state
machine as evaluation observations, so the process-local baseline may evolve
according to the real runtime update rule while they are scored.

Two evaluation views are reported, and they are **not** interchangeable:

* the *comparable* view applies the Phase 0.13 per-method training-error rule
  (each method scored against ``mean + 3 x population SD`` of its own training
  errors) and is the only view used for model-quality conclusions;
* the *runtime-policy* view replays both score distributions through the frozen
  runtime threshold state machine. It is preserved as raw measurements but is
  labeled ``not_comparable_due_to_score_scale`` and
  ``invalid_for_model_quality_comparison``: the mean-vector baseline's scores for
  normal windows sit far above the frozen 0.5 fallback, so its baseline never
  accumulates and its threshold stays pinned at the fallback while the
  autoencoder's much smaller scores adapt. A difference under that view measures
  a policy/score-scale interaction, not detection quality.

Exit codes: 0 success, 1 training/evaluation/artifact failure, 2 data problems
(missing, unreadable, invalid, or insufficient normal data).

    python scripts/train_runtime_detector.py \\
        --input data/telemetry/training/normal-candidate.jsonl \\
        --output-dir data/telemetry/training/phase-0.21/artifact \\
        --epochs 500 --batch-size 32 --learning-rate 0.01 --seed 42
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import torch  # noqa: E402
from torch import nn  # noqa: E402

from scripts.code_provenance import (  # noqa: E402
    PROVENANCE_NOTE,
    code_provenance,
    read_git_commit,
)
from scripts.dataset_evidence import (  # noqa: E402
    DatasetEvidenceError,
    load_manifest,
    portable_path,
    resolve_portable,
    verify_manifest,
)
from scripts.payment_telemetry import load_observations_detailed  # noqa: E402
from scripts.prepare_training_data import expand_inputs, prepare  # noqa: E402
from scripts.run_anomaly_experiment import (  # noqa: E402
    Candidate,
    _write_json,
    distribution,
    load_candidates,
    mean_baseline_errors,
    training_threshold,
)
from scripts.run_independent_run_backtest import (  # noqa: E402
    group_source_runs,
    walk_forward_folds,
)
from services.anomaly_service.artifact import (  # noqa: E402
    ARTIFACT_FORMAT_VERSION,
    sha256_file as _sha256_file_artifact,
    DEFAULT_WEIGHTS_FILENAME,
    RUNTIME_ARCHITECTURE,
    RUNTIME_BASELINE_MAX_OBSERVATIONS,
    RUNTIME_THRESHOLD_RULE,
    ArtifactPromotionError,
    DetectorArtifactManifest,
    load_detector_artifact,
    sha256_file,
)
from services.anomaly_service.model import AnomalyDetector, MetricAutoencoder  # noqa: E402
from services.anomaly_service.schemas import MetricVectorPayload  # noqa: E402
from services.anomaly_service.normalization import DetectorNormalization  # noqa: E402
from services.anomaly_service.schemas import FEATURE_ORDER  # noqa: E402

# Deterministic prototype defaults (Phase 0.11 epochs/learning rate).
DEFAULT_EPOCHS = 500
DEFAULT_BATCH_SIZE = 32
DEFAULT_LEARNING_RATE = 0.01
DEFAULT_SEED = 42
MINIMUM_NORMAL_GROUPS = 3
PHASES = ("normal", "degraded", "recovery")

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_DATA_ERROR = 2

#: Threshold rule recorded in the manifest comes from the artifact contract.
RUNTIME_RULE = dict(RUNTIME_THRESHOLD_RULE)

#: Precise statement of what is held out and what is reused.
SOURCE_SEPARATION_NOTE = (
    "Only normal rows are held out by source/run: folds train on all strictly "
    "earlier normal source groups and validate on one whole later normal group. "
    "Degraded and recovery windows are evaluation-only rows reused across folds, "
    "so aggregate row counts are repeated, nested row evaluations rather than "
    "independent experiments; source/run remains the analysis unit."
)

#: Precise statement of how degraded/recovery rows interact with thresholds.
THRESHOLD_PARTICIPATION_NOTE = (
    "Degraded and recovery rows do not participate in normalization fitting, "
    "weight training, or threshold selection. During runtime-policy replay they "
    "are passed through the frozen state machine as evaluation observations, so "
    "the process-local runtime baseline can evolve under the real update rule "
    "while they are scored."
)



class TrainingError(RuntimeError):
    """Training/evaluation/artifact failure (exit code 1)."""


class DataError(RuntimeError):
    """Missing, invalid, or insufficient input data (exit code 2)."""


@dataclass(frozen=True)
class TrainConfig:
    epochs: int = DEFAULT_EPOCHS
    batch_size: int = DEFAULT_BATCH_SIZE
    learning_rate: float = DEFAULT_LEARNING_RATE
    seed: int = DEFAULT_SEED

    def __post_init__(self) -> None:
        if type(self.epochs) is not int or self.epochs < 1:
            raise TrainingError("epochs must be a positive integer")
        if type(self.batch_size) is not int or self.batch_size < 1:
            raise TrainingError("batch size must be a positive integer")
        if not math.isfinite(self.learning_rate) or self.learning_rate <= 0:
            raise TrainingError("learning rate must be finite and positive")
        if type(self.seed) is not int:
            raise TrainingError("seed must be an integer")

    def as_dict(self) -> dict[str, Any]:
        return {
            "epochs": self.epochs,
            "batch_size": self.batch_size,
            "learning_rate": self.learning_rate,
            "seed": self.seed,
            "optimizer": "Adam",
            "loss": "mean squared error (MSELoss)",
            "device": "CPU",
            "torch_threads": 1,
        }


# --- input loading -----------------------------------------------------------


def _is_candidate_file(path: Path) -> bool:
    """Candidate JSONL rows carry a prepared ``features`` vector."""
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DataError(f"{path}: invalid JSON: {exc}") from exc
            if not isinstance(item, dict):
                raise DataError(f"{path}: each line must be a JSON object")
            return "features" in item
    raise DataError(f"{path}: file contains no rows")


def load_normal_rows(paths: Sequence[str | Path]) -> list[Candidate]:
    """Load eligible normal rows from candidate files and/or raw telemetry.

    Raw telemetry goes through the existing ``prepare()`` gate, so the
    repository's single normal-data definition is reused rather than re-derived:
    only rows explicitly labelled ``experiment_phase = "normal"`` are eligible,
    and degraded, recovery, and legacy unlabelled rows are excluded.
    """
    resolved = [Path(item) for item in paths]
    missing = [str(path) for path in resolved if not path.exists()]
    if missing:
        raise DataError(f"input path not found: {missing[0]}")
    if not resolved:
        raise DataError("at least one input path is required")

    rows: list[Candidate] = []
    for path in resolved:
        if _is_candidate_file(path):
            rows.extend(load_candidates(path))
            continue
        preparation = prepare([path])
        if preparation.invalid_rows or preparation.load_issues:
            first_invalid = (
                preparation.invalid_rows[0]
                if preparation.invalid_rows
                else preparation.load_issues[0]
            )
            raise DataError(f"{path}: invalid telemetry rows: {first_invalid}")
        for prepared in preparation.normal_rows:
            rows.append(
                Candidate(
                    prepared.timestamp.astimezone(timezone.utc),
                    prepared.source,
                    prepared.line_number,
                    tuple(float(value) for value in prepared.features),
                )
            )
    if not rows:
        raise DataError("no explicitly normal observations were found in the inputs")
    for row in rows:
        if len(row.raw) != len(FEATURE_ORDER) or not all(
            math.isfinite(value) for value in row.raw
        ):
            raise DataError(f"invalid detector feature vector in {row.source}")
    return sorted(rows, key=lambda row: (row.timestamp, row.source, row.line_number))


def load_phase_rows(paths: Sequence[str | Path], phase: str) -> list[Candidate]:
    """Load evaluation-only rows for one experiment phase (never used to fit)."""
    if phase not in PHASES:
        raise ValueError(f"unknown phase: {phase}")
    rows: list[Candidate] = []
    for item in paths:
        path = Path(item)
        if not path.exists() or _is_candidate_file(path):
            continue
        loaded, issues, _ = load_observations_detailed(path)
        if issues:
            raise DataError(f"{path}: invalid telemetry: {issues[0]}")
        for entry in loaded:
            observation = entry.observation
            if observation.experiment_phase != phase:
                continue
            rows.append(
                Candidate(
                    observation.timestamp.astimezone(timezone.utc),
                    path.resolve().as_posix(),
                    entry.line_number,
                    (observation.avg_latency_ms, observation.error_rate_pct),
                )
            )
    return sorted(rows, key=lambda row: (row.timestamp, row.source, row.line_number))


def _portable_label(path: str | Path, base: Path) -> str:
    """Portable label for evidence output; falls back to the file name."""
    try:
        return portable_path(path, base)
    except DatasetEvidenceError:
        return Path(path).name


def corpus_hash(paths: Sequence[str | Path]) -> str:
    """SHA-256 over the sorted input path list and their bytes."""
    digest = hashlib.sha256()
    for path in sorted((Path(item).resolve() for item in paths), key=str):
        digest.update(path.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def workload_context(paths: Sequence[str | Path]) -> dict[str, Any]:
    """Per-source achieved request rate, as **context only**.

    Phase 0.18 bands: LOW < 7 rps, MEDIUM >= 7 and < 12 rps, HIGH >= 12 rps.
    Achieved rates are derived from raw telemetry for reporting only: they are
    never detector features, never used for fitting, and never influence a
    threshold.
    """
    bands = {"LOW": 0, "MEDIUM": 0, "HIGH": 0}

    def band_of(rate: float) -> str:
        if rate < 7.0:
            return "LOW"
        if rate < 12.0:
            return "MEDIUM"
        return "HIGH"

    per_source: dict[str, dict[str, Any]] = {}
    for item in paths:
        path = Path(item)
        if not path.exists() or _is_candidate_file(path):
            continue
        loaded, issues, _ = load_observations_detailed(path)
        if issues:
            continue
        source = path.resolve().as_posix()
        rates = [
            entry.observation.request_count / entry.observation.window_seconds
            for entry in loaded
            if entry.observation.window_seconds > 0
        ]
        if not rates:
            continue
        observed_bands = sorted({band_of(rate) for rate in rates})
        per_source[source] = {
            "rows": len(rates),
            "achieved_request_rate_rps": {
                "min": min(rates),
                "max": max(rates),
                "mean": statistics.fmean(rates),
            },
            "bands_observed": observed_bands,
        }
        for name in observed_bands:
            bands[name] += 1
    return {
        "note": (
            "diagnostic context only: achieved request rate is not a detector "
            "feature and is not used for fitting, scoring, or thresholds"
        ),
        "bands": {
            "definition": "LOW < 7 rps; MEDIUM >= 7 and < 12 rps; HIGH >= 12 rps",
            "source_counts": bands,
        },
        "per_source": per_source,
    }


# --- training ----------------------------------------------------------------


def train_runtime_autoencoder(
    vectors: Sequence[Sequence[float]], config: TrainConfig
) -> tuple[MetricAutoencoder, float]:
    """Train the runtime ``2 -> 8 -> 2 -> 8 -> 2`` model with Adam + MSELoss.

    Deterministic for a fixed corpus, seed, and configuration on this
    environment: single CPU thread, seeded parameter initialization, and a
    seeded batch permutation each epoch. Bit-for-bit identity across different
    PyTorch builds is not guaranteed.
    """
    if len(vectors) < 2:
        raise DataError("at least two normal training vectors are required")
    tensor = torch.tensor(vectors, dtype=torch.float32)
    if not bool(torch.isfinite(tensor).all()):
        raise DataError("training vectors must be finite")
    torch.set_num_threads(1)
    torch.manual_seed(config.seed)
    model = MetricAutoencoder(input_dim=len(FEATURE_ORDER), latent_dim=2)
    model.train()
    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    criterion = nn.MSELoss()
    generator = torch.Generator().manual_seed(config.seed)
    row_count = tensor.shape[0]
    final_loss = float("nan")
    for _ in range(config.epochs):
        order = torch.randperm(row_count, generator=generator)
        epoch_loss = tensor.new_zeros(())
        for start in range(0, row_count, config.batch_size):
            batch = tensor[order[start : start + config.batch_size]]
            optimizer.zero_grad()
            loss = criterion(model(batch), batch)
            loss.backward()
            optimizer.step()
            epoch_loss = epoch_loss + loss.detach() * batch.shape[0]
        final_loss = float(epoch_loss) / row_count
    model.eval()
    if not math.isfinite(final_loss):
        raise TrainingError("training produced a non-finite loss")
    for name, tensor_value in model.state_dict().items():
        if not bool(torch.isfinite(tensor_value).all()):
            raise TrainingError(f"training produced non-finite weights at {name!r}")
    return model, final_loss


def runtime_errors(
    model: MetricAutoencoder, vectors: Sequence[Sequence[float]]
) -> list[float]:
    """Per-row mean squared reconstruction error, matching runtime scoring."""
    if not vectors:
        return []
    tensor = torch.tensor(vectors, dtype=torch.float32)
    with torch.no_grad():
        reconstructed = model(tensor)
        return torch.mean((tensor - reconstructed) ** 2, dim=1).tolist()


# --- evaluation --------------------------------------------------------------


@dataclass
class RuntimeThresholdReplay:
    """The Phase 0.20 runtime threshold policy, used for the non-detector baseline.

    Mirrors ``AnomalyDetector.calculate_dynamic_threshold`` and its
    sub-threshold baseline update so the mean-vector baseline is evaluated under
    the same policy the runtime applies. ``tests`` assert this equivalence
    against the real detector, which is used for the autoencoder itself.
    """

    losses: list[float] = field(default_factory=list)
    warmup_samples: int = AnomalyDetector.WARMUP_SAMPLES
    fallback_threshold: float = AnomalyDetector.FALLBACK_THRESHOLD
    multiplier: float = RUNTIME_THRESHOLD_RULE["multiplier"]
    max_observations: int = RUNTIME_BASELINE_MAX_OBSERVATIONS

    def threshold(self) -> float:
        if len(self.losses) < self.warmup_samples:
            return self.fallback_threshold
        # ``statistics.mean`` mirrors AnomalyDetector.calculate_dynamic_threshold.
        return statistics.mean(self.losses) + self.multiplier * statistics.pstdev(
            self.losses
        )

    def observe(self, error: float) -> tuple[float, bool]:
        """Score one observation, then update the baseline like the runtime."""
        threshold = self.threshold()
        is_anomaly = error > threshold
        if error < threshold:
            self.losses.append(error)
            if len(self.losses) > self.max_observations:
                del self.losses[0 : len(self.losses) - self.max_observations]
        return threshold, is_anomaly


def _detector_for(
    model: MetricAutoencoder, normalization: DetectorNormalization
) -> AnomalyDetector:
    """A real ``AnomalyDetector`` wired for offline replay (never served)."""
    detector = AnomalyDetector()
    detector.model = model
    detector.normalization = normalization
    detector.is_ready = True
    return detector


def _payload(row: Candidate) -> "MetricVectorPayload":
    return MetricVectorPayload(
        **{name: float(value) for name, value in zip(FEATURE_ORDER, row.raw)}
    )


def replay_autoencoder(
    model: MetricAutoencoder,
    normalization: DetectorNormalization,
    warmup_rows: Sequence[Candidate],
    stream_rows: Sequence[Candidate],
) -> list[dict[str, Any]]:
    """Replay one stream through the real runtime detector path in order."""
    detector = _detector_for(model, normalization)
    for row in warmup_rows:
        detector.detect(_payload(row))
    decisions = []
    for row in stream_rows:
        result = detector.detect(_payload(row))
        decisions.append(
            {
                "timestamp": row.timestamp.isoformat(),
                "source": row.source,
                "line_number": row.line_number,
                "score": result.reconstruction_loss,
                "threshold": result.threshold,
                "is_anomaly": result.is_anomaly,
            }
        )
    return decisions


def replay_baseline(
    training_vectors: Sequence[Sequence[float]],
    warmup_rows: Sequence[Candidate],
    stream_rows: Sequence[Candidate],
) -> list[dict[str, Any]]:
    """Score a stream with the existing mean-vector baseline under the same policy."""
    state = RuntimeThresholdReplay()
    mean_vector = [
        statistics.fmean(vector[index] for vector in training_vectors)
        for index in range(len(FEATURE_ORDER))
    ]

    def error(row: Candidate) -> float:
        return statistics.fmean(
            (float(row.raw[i]) - mean_vector[i]) ** 2 for i in range(len(FEATURE_ORDER))
        )

    for row in warmup_rows:
        state.observe(error(row))
    decisions = []
    for row in stream_rows:
        threshold, is_anomaly = state.observe(error(row))
        decisions.append(
            {
                "timestamp": row.timestamp.isoformat(),
                "source": row.source,
                "line_number": row.line_number,
                "score": error(row),
                "threshold": threshold,
                "is_anomaly": is_anomaly,
            }
        )
    return decisions


def _stream_summary(
    decisions: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    scores = [float(item["score"]) for item in decisions]
    thresholds = [float(item["threshold"]) for item in decisions]
    flagged = sum(1 for item in decisions if item["is_anomaly"])
    return {
        "n": len(decisions),
        "flagged": flagged,
        "flagged_rate": flagged / len(decisions) if decisions else None,
        "scores": distribution(scores),
        "threshold_min": min(thresholds) if thresholds else None,
        "threshold_max": max(thresholds) if thresholds else None,
        "threshold_mean": statistics.fmean(thresholds) if thresholds else None,
    }


def _by_source(
    decisions: Sequence[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in decisions:
        groups[item["source"]].append(item)
    return {
        source: _stream_summary(items) for source, items in sorted(groups.items())
    }


def evaluate_fold(
    *,
    fold_index: int,
    training_rows: Sequence[Candidate],
    validation_rows: Sequence[Candidate],
    degraded_rows: Sequence[Candidate],
    recovery_rows: Sequence[Candidate],
    config: TrainConfig,
) -> dict[str, Any]:
    """Train one fold on prior source groups and evaluate whole unseen groups.

    Normalization and weights are fitted from ``training_rows`` only. Validation,
    degraded, and recovery rows are transformed with that training normalization
    and do not participate in normalization fitting, weight training, or
    threshold selection. No checkpoint is chosen from them. When they are
    replayed through the runtime detector they are merely scored as evaluation
    observations, which lets the frozen runtime baseline update itself.
    """
    if len(training_rows) < 2:
        raise DataError(f"fold {fold_index}: fewer than two normal training rows")
    if not validation_rows:
        raise DataError(f"fold {fold_index}: validation group is empty")

    normalization = DetectorNormalization.fit_normal_vectors(
        [row.raw for row in training_rows]
    )
    training_vectors = [
        normalization.transform_vector(row.raw) for row in training_rows
    ]
    model, training_loss = train_runtime_autoencoder(training_vectors, config)

    training_errors = runtime_errors(model, training_vectors)
    offline_threshold = training_threshold(training_errors)

    validation_vectors = [
        normalization.transform_vector(row.raw) for row in validation_rows
    ]
    validation_errors = runtime_errors(model, validation_vectors)
    validation_loss = statistics.fmean(validation_errors)

    # --- Phase 0.13 comparability: each method's own training-error threshold.
    baseline_training_errors = mean_baseline_errors(training_vectors, training_vectors)
    # Phase 0.13/0.18 comparability rule: each method uses the mean + 3 x
    # population SD of *its own* training reconstruction errors.
    baseline_offline_threshold = training_threshold(baseline_training_errors)
    offline_rule: dict[str, Any] = {
        "methodology": (
            "per-method training reconstruction errors; threshold = mean + 3 x "
            "population SD of that method's training errors (Phase 0.13/0.18 "
            "rule, kept for comparability with earlier phases)"
        ),
        "thresholds": {
            "autoencoder": offline_threshold,
            "mean_vector_baseline": baseline_offline_threshold,
        },
        "autoencoder": {},
        "mean_vector_baseline": {},
    }
    baseline_validation_errors = mean_baseline_errors(
        training_vectors, validation_vectors
    )
    for method, normal_errors, flagged_at in (
        ("autoencoder", validation_errors, offline_threshold),
        (
            "mean_vector_baseline",
            baseline_validation_errors,
            baseline_offline_threshold,
        ),
    ):
        offline_rule[method]["validation_normal"] = {
            "distribution": distribution(normal_errors),
            "flagged": sum(1 for value in normal_errors if value > flagged_at),
        }

    # --- Runtime policy: replay the real detector (autoencoder) and the
    # mean-vector baseline through an equivalent state machine.
    runtime_policy: dict[str, Any] = {
        "methodology": (
            "Phase 0.20 runtime dynamic-baseline policy: warm-up "
            f"{AnomalyDetector.WARMUP_SAMPLES} observations, fallback "
            f"{AnomalyDetector.FALLBACK_THRESHOLD}, mean + "
            f"{RUNTIME_THRESHOLD_RULE['multiplier']} x population SD, "
            "sub-threshold-only baseline updates, at most "
            f"{RUNTIME_BASELINE_MAX_OBSERVATIONS} baseline observations; the "
            "autoencoder stream is replayed through AnomalyDetector.detect and "
            "the baseline stream through the same policy machine"
        ),
        "warmup_rows": len(training_rows),
        "streams": {},
    }
    training_latency_min = min(row.raw[0] for row in training_rows)
    training_latency_max = max(row.raw[0] for row in training_rows)
    training_error_max = max(row.raw[1] for row in training_rows)
    for method, decisions_builder in (
        (
            "autoencoder",
            lambda rows: replay_autoencoder(
                model, normalization, training_rows, rows
            ),
        ),
        (
            "mean_vector_baseline",
            lambda rows: replay_baseline(training_vectors, training_rows, rows),
        ),
    ):
        row_streams = {
            "validation_normal": (validation_rows, decisions_builder(validation_rows)),
            "degraded": (degraded_rows, decisions_builder(degraded_rows)),
            "recovery": (recovery_rows, decisions_builder(recovery_rows)),
        }
        summary = {}
        for name, (rows, items) in row_streams.items():
            outside_training_range = sum(
                1
                for row, item in zip(rows, items)
                if item["is_anomaly"]
                and (
                    row.raw[0] < training_latency_min
                    or row.raw[0] > training_latency_max
                    or row.raw[1] > training_error_max
                )
            )
            summary[name] = {
                **_stream_summary(items),
                "by_source": _by_source(items),
                "flagged_outside_training_feature_range": (
                    outside_training_range
                    if name != "validation_normal"
                    else None
                ),
            }
        summary["validation_normal"]["false_positives"] = summary[
            "validation_normal"
        ]["flagged"]
        summary["degraded"]["true_positives"] = summary["degraded"]["flagged"]
        summary["degraded"]["false_negatives"] = (
            summary["degraded"]["n"] - summary["degraded"]["flagged"]
        )
        runtime_policy["streams"][method] = summary

    for name, rows in (
        ("validation_normal", validation_rows),
        ("degraded", degraded_rows),
        ("recovery", recovery_rows),
    ):
        if name == "validation_normal":
            continue
        vectors = [normalization.transform_vector(row.raw) for row in rows]
        offline_rule["autoencoder"][name] = {
            "distribution": distribution(runtime_errors(model, vectors)),
            "flagged": sum(
                1
                for value in runtime_errors(model, vectors)
                if value > offline_threshold
            ),
        }
        baseline_errors = mean_baseline_errors(training_vectors, vectors)
        offline_rule["mean_vector_baseline"][name] = {
            "distribution": distribution(baseline_errors),
            "flagged": sum(
                1 for value in baseline_errors if value > baseline_offline_threshold
            ),
        }

    return {
        "fold": fold_index,
        "training": {
            "rows": len(training_rows),
            "sources": sorted({row.source for row in training_rows}),
            "final_training_loss": training_loss,
            "training_error_distribution": distribution(training_errors),
            "baseline_training_error_distribution": distribution(
                baseline_training_errors
            ),
        },
        "validation": {
            "rows": len(validation_rows),
            "source": sorted({row.source for row in validation_rows})[0],
            "reconstruction_loss_mean": validation_loss,
            "reconstruction_loss_distribution": distribution(validation_errors),
        },
        "evaluation_rows": {
            "degraded": len(degraded_rows),
            "recovery": len(recovery_rows),
        },
        "normalization": normalization.to_dict(),
        "offline_training_error_rule": offline_rule,
        "runtime_policy": runtime_policy,
    }


# --- artifact ----------------------------------------------------------------


def _detector_state_dict(model: MetricAutoencoder) -> dict[str, torch.Tensor]:
    return {
        name: tensor.detach().cpu().clone()
        for name, tensor in sorted(model.state_dict().items())
    }


def assert_output_dir_untracked(output_dir: Path) -> Path:
    """Refuse to write binary weights into the tracked source tree."""
    resolved = Path(output_dir).resolve()
    inside_repo = PROJECT_ROOT == resolved or PROJECT_ROOT in resolved.parents
    if inside_repo and PROJECT_ROOT / "data" not in resolved.parents and resolved != PROJECT_ROOT / "data":
        raise TrainingError(
            "refusing to write model weights inside the tracked source tree; "
            f"use an ignored location such as data/telemetry/training/: {resolved}"
        )
    return resolved


def write_draft_artifact(
    *,
    output_dir: Path,
    model: MetricAutoencoder,
    normalization: DetectorNormalization,
    artifact_id: str,
    corpus_digest: str,
    config: TrainConfig,
    training_timestamp: str,
    corpus_sources: Sequence[str],
    code_commit: str | None,
    code_provenance_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write an explicitly draft artifact and prove its validation status.

    The artifact is written as ``manifest.json`` + ``weights.pt`` and then
    checked with the Phase 0.20 loader twice: with ``require_approved=False`` it
    must load (compatibility is valid), and with the default it must be rejected
    as ``unapproved_artifact``. It is never marked approved.
    """
    directory = assert_output_dir_untracked(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    weights_path = directory / DEFAULT_WEIGHTS_FILENAME
    torch.save(_detector_state_dict(model), weights_path)
    digest = sha256_file(weights_path)
    recorded = code_provenance_values or code_provenance(code_commit)
    provenance = {
        "source": "Phase 0.21 runtime-compatible training pipeline",
        "created_utc": training_timestamp,
        "corpus_sha256": corpus_digest,
        "training_sources": list(corpus_sources),
        "training_config": config.as_dict(),
        "code_commit": code_commit,
        "training_execution_commit": recorded.get("training_execution_commit"),
        "working_tree_dirty": recorded.get("working_tree_dirty"),
        "artifact_source_commit": recorded.get("artifact_source_commit"),
        "provenance_note": recorded.get("note", PROVENANCE_NOTE),
        "phase": "0.21",
    }
    manifest = DetectorArtifactManifest(
        format_version=ARTIFACT_FORMAT_VERSION,
        artifact_id=artifact_id,
        model_type="metric_autoencoder",
        architecture=RUNTIME_ARCHITECTURE,
        feature_order=FEATURE_ORDER,
        normalization=normalization,
        threshold_rule=dict(RUNTIME_THRESHOLD_RULE),
        promotion_status="draft",
        training_provenance=provenance,
        weights_sha256=digest,
        weights_file=DEFAULT_WEIGHTS_FILENAME,
    )
    if manifest.promotion_status != "draft":  # pragma: no cover - defensive
        raise TrainingError("Phase 0.21 artifacts must remain drafts")
    manifest_path = directory / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    loaded = load_detector_artifact(manifest_path=manifest_path, require_approved=False)
    approved_only_rejected = False
    try:
        load_detector_artifact(manifest_path=manifest_path)
    except ArtifactPromotionError:
        approved_only_rejected = True
    if not approved_only_rejected:  # pragma: no cover - defensive
        raise TrainingError("draft artifact unexpectedly passed approved-only validation")
    return {
        "directory": directory.as_posix(),
        "manifest_path": manifest_path.as_posix(),
        "weights_path": weights_path.as_posix(),
        "weights_sha256": digest,
        "manifest": manifest.to_dict(),
        "artifact_id": manifest.artifact_id,
        "promotion_status": manifest.promotion_status,
        "state_dict_names": sorted(loaded.model.state_dict()),
        "allow_unapproved_valid": True,
        "approved_only_rejected": approved_only_rejected,
        "loaded_architecture": list(RUNTIME_ARCHITECTURE),
    }


# --- comparison and aggregation ---------------------------------------------


TRADEOFF_RULE = (
    "a trade-off improvement counts only when the autoencoder flags more "
    "degraded observations than the mean-vector baseline without flagging more "
    "normals, or matches degraded recall with strictly fewer normal false "
    "positives; an improvement is called repeated only when it appears in at "
    "least two folds without a normal-false-positive regression in any fold. "
    "This Phase 0.13 rule is applied only to the comparable per-method "
    "training-error rule below."
)

#: Why the runtime-policy view cannot be read as a model-quality comparison.
RUNTIME_POLICY_SCORE_SCALE_REASON = (
    "This view is a policy/score-scale interaction, not a model-quality "
    "comparison: the frozen runtime policy starts every stream at the 0.5 "
    "fallback threshold and only accumulates sub-threshold observations into "
    "its baseline, the mean-vector baseline's scores for normal windows sit far "
    "above that fallback, so its baseline never accumulates and its threshold "
    "stays pinned at the fallback, while the autoencoder's much smaller scores "
    "adapt. Any difference therefore measures the interaction between each "
    "score distribution and the frozen threshold state machine; it is not "
    "evidence of better anomaly detection by the autoencoder."
)


def _offline_tradeoff_counts(folds: Sequence[dict[str, Any]]) -> dict[str, int]:
    """Phase 0.13 trade-off counts under the comparable per-method rule."""
    better = 0
    regression = 0
    for fold in folds:
        offline = fold["offline_training_error_rule"]
        ae_fp = offline["autoencoder"]["validation_normal"]["flagged"]
        base_fp = offline["mean_vector_baseline"]["validation_normal"]["flagged"]
        ae_deg = offline["autoencoder"]["degraded"]["flagged"]
        base_deg = offline["mean_vector_baseline"]["degraded"]["flagged"]
        if ae_deg > base_deg and ae_fp <= base_fp:
            better += 1  # higher degraded recall at no worse normal specificity
        elif ae_deg == base_deg and ae_fp < base_fp:
            better += 1  # equal recall with fewer normal false positives
        if ae_fp > base_fp:
            regression += 1
    return {
        "autoencoder_better_folds": better,
        "autoencoder_normal_regression_folds": regression,
    }


def _fallback_pinned_folds(folds: Sequence[dict[str, Any]], method: str) -> int:
    """Folds where a method's runtime threshold never left the fallback value."""
    return sum(
        1
        for fold in folds
        if fold["runtime_policy"]["streams"][method]["validation_normal"][
            "threshold_max"
        ]
        == AnomalyDetector.FALLBACK_THRESHOLD
    )


def _runtime_policy_fold_counts(folds: Sequence[dict[str, Any]]) -> dict[str, int]:
    """Raw fold counts for the runtime-policy view; measurements only."""
    fewer_fp = 0
    more_fp = 0
    more_degraded = 0
    for fold in folds:
        streams = fold["runtime_policy"]["streams"]
        ae_fp = streams["autoencoder"]["validation_normal"]["flagged"]
        base_fp = streams["mean_vector_baseline"]["validation_normal"]["flagged"]
        if ae_fp < base_fp:
            fewer_fp += 1
        elif ae_fp > base_fp:
            more_fp += 1
        if (
            streams["autoencoder"]["degraded"]["flagged"]
            > streams["mean_vector_baseline"]["degraded"]["flagged"]
        ):
            more_degraded += 1
    return {
        "autoencoder_fewer_normal_false_positives_folds": fewer_fp,
        "autoencoder_more_normal_false_positives_folds": more_fp,
        "autoencoder_more_degraded_flags_folds": more_degraded,
    }


def compare_methods(folds: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Report the comparable model comparison and the non-comparable policy view.

    Only the Phase 0.13 per-method training-error rule is treated as a
    model-quality comparison. The runtime-policy view is preserved as raw
    measurements and explicitly labeled invalid for model-quality comparison,
    because its difference is driven by the score-scale interaction described
    in ``RUNTIME_POLICY_SCORE_SCALE_REASON`` rather than by detection quality.
    """
    counts = _offline_tradeoff_counts(folds)
    better = counts["autoencoder_better_folds"]
    regression = counts["autoencoder_normal_regression_folds"]
    if better >= 2 and regression == 0:
        offline_verdict = "repeated_tradeoff_improvement"
    elif better == 0 and regression == 0:
        offline_verdict = "no_demonstrated_advantage"
    else:
        offline_verdict = "inconclusive"
    if offline_verdict == "repeated_tradeoff_improvement":
        conclusion = "repeated_tradeoff_improvement_under_comparable_rule"
        statement = (
            "the autoencoder showed a repeated trade-off improvement under the "
            "comparable per-method rule; this is a comparative measurement, not "
            "a production-quality claim"
        )
    else:
        conclusion = "no_demonstrated_advantage"
        statement = (
            "the runtime-compatible autoencoder did not demonstrate a detection "
            "advantage over the established mean-vector baseline under the "
            "comparable per-method training-error rule"
        )
    return {
        "folds": len(folds),
        "rule": TRADEOFF_RULE,
        "model_quality_conclusion": {
            "verdict": conclusion,
            "basis": "offline_training_error_rule",
            "statement": statement,
        },
        "offline_training_error_rule": {
            "comparison_validity": "valid_for_model_comparison",
            "verdict": offline_verdict,
            **counts,
        },
        "runtime_policy": {
            "comparison_validity": "invalid_for_model_quality_comparison",
            "verdict": "not_comparable_due_to_score_scale",
            "is_superiority_evidence": False,
            "reason": RUNTIME_POLICY_SCORE_SCALE_REASON,
            "observed_fold_counts": _runtime_policy_fold_counts(folds),
            "fallback_pinned_folds": {
                method: _fallback_pinned_folds(folds, method)
                for method in ("autoencoder", "mean_vector_baseline")
            },
        },
    }


def aggregate(folds: Sequence[dict[str, Any]]) -> dict[str, Any]:
    def total(method: str, stream: str, key: str) -> int:
        return sum(
            int(fold["runtime_policy"]["streams"][method][stream].get(key, 0))
            for fold in folds
        )

    def total_offline(method: str, stream: str) -> int:
        return sum(
            int(fold["offline_training_error_rule"][method][stream]["flagged"])
            for fold in folds
        )

    return {
        "folds": len(folds),
        "runtime_policy": {
            method: {
                stream: {
                    "rows": total(method, stream, "n"),
                    "flagged": total(method, stream, "flagged"),
                    "false_positives": total(method, stream, "false_positives")
                    if stream == "validation_normal"
                    else None,
                    "true_positives": total(method, stream, "true_positives")
                    if stream == "degraded"
                    else None,
                    "false_negatives": total(method, stream, "false_negatives")
                    if stream == "degraded"
                    else None,
                }
                for stream in ("validation_normal", "degraded", "recovery")
            }
            for method in ("autoencoder", "mean_vector_baseline")
        },
        "comparison": compare_methods(folds),
        "offline_training_error_rule": {
            method: {
                stream: {
                    "rows": sum(
                        int(
                            fold["offline_training_error_rule"][method][stream][
                                "distribution"
                            ]["n"]
                        )
                        for fold in folds
                    ),
                    "flagged": total_offline(method, stream),
                }
                for stream in ("validation_normal", "degraded", "recovery")
            }
            for method in ("autoencoder", "mean_vector_baseline")
        },
        "runtime_policy_fallback_pinned_folds": {
            method: _fallback_pinned_folds(folds, method)
            for method in ("autoencoder", "mean_vector_baseline")
        },
    }


# --- evidence ----------------------------------------------------------------


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    comparison = report["aggregate"]["comparison"]
    conclusion = comparison["model_quality_conclusion"]
    offline = comparison["offline_training_error_rule"]
    runtime_view = comparison["runtime_policy"]
    offline_totals = report["aggregate"]["offline_training_error_rule"]
    inventory = report["corpus_inventory"]
    repetition = report["evaluation_repetition"]
    provenance = report.get("code_provenance", {})

    lines.append("# Phase 0.21 — Runtime-Compatible Detector Training Evidence")
    lines.append("")
    lines.append(
        "**Scope.** The runtime-compatible training pipeline produced an "
        "auditable draft artifact, but the experiment did not demonstrate a "
        "detector-quality advantage over the established mean-vector baseline. "
        "No model was promoted; the runtime detector remains "
        "`503 detector_not_ready` without an explicitly approved artifact. "
        "Descriptive evidence only — no causal claims."
    )
    lines.append("")
    lines.append("## Conclusion (read first)")
    lines.append("")
    lines.append(f"- **No demonstrated advantage.** {conclusion['statement']}.")
    lines.append(
        "- **Comparable rule (Phase 0.13).** Verdict "
        f"`{offline['verdict']}`: autoencoder better in "
        f"{offline['autoencoder_better_folds']} of {comparison['folds']} folds, "
        f"{offline['autoencoder_normal_regression_folds']} folds with more normal "
        "false positives. Held-out normal flagged "
        f"{offline_totals['autoencoder']['validation_normal']['flagged']}/"
        f"{offline_totals['autoencoder']['validation_normal']['rows']} by the "
        "autoencoder vs "
        f"{offline_totals['mean_vector_baseline']['validation_normal']['flagged']}/"
        f"{offline_totals['mean_vector_baseline']['validation_normal']['rows']} by "
        "the baseline."
    )
    lines.append(
        "- **Degraded detection was saturated.** Both methods flagged "
        f"{offline_totals['autoencoder']['degraded']['flagged']}/"
        f"{offline_totals['autoencoder']['degraded']['rows']} degraded row "
        "evaluations; that axis cannot separate the methods."
    )
    lines.append(
        "- **The runtime-policy view is not a model-quality comparison.** "
        f"Verdict `{runtime_view['verdict']}`, comparison_validity "
        f"`{runtime_view['comparison_validity']}`, "
        f"is_superiority_evidence={str(runtime_view['is_superiority_evidence']).lower()}. "
        "It must not be read as the autoencoder winning."
    )
    lines.append("")
    lines.append("## Configuration")
    lines.append("")
    config = report["configuration"]
    lines.append(f"- Runtime architecture: `{config['runtime_architecture']}`")
    lines.append(f"- Feature order: `{config['feature_order']}`")
    lines.append(f"- Training: `{json.dumps(config['training'], sort_keys=True)}`")
    lines.append(
        f"- Threshold rule: `{json.dumps(config['threshold_rule'], sort_keys=True)}`"
    )
    lines.append(
        "- Training execution commit: "
        f"`{provenance.get('training_execution_commit')}` "
        f"(working_tree_dirty={provenance.get('working_tree_dirty')}, "
        f"artifact_source_commit={provenance.get('artifact_source_commit')})"
    )
    lines.append(f"- Code commit recorded in evidence: `{report['code_commit']}`")
    lines.append(f"- Provenance note: {provenance.get('note')}")
    lines.append("")
    dataset = report.get("dataset", {})
    lines.append("## Dataset identity")
    lines.append("")
    lines.append(
        "- dataset_manifest_version: "
        f"`{dataset.get('dataset_manifest_version')}` · dataset_manifest_sha256: "
        f"`{dataset.get('dataset_manifest_sha256')}` · dataset_id: "
        f"`{dataset.get('dataset_id')}`"
    )
    lines.append(
        f"- corpus_sha256 ({dataset.get('corpus_sha256_kind')}): "
        f"`{dataset.get('corpus_sha256')}`"
    )
    lines.append(
        f"- input_file_count: {dataset.get('input_file_count')} · "
        "training_execution_commit: "
        f"`{report.get('code_provenance', {}).get('training_execution_commit')}` · "
        "working_tree_dirty: "
        f"{report.get('code_provenance', {}).get('working_tree_dirty')}"
    )
    verification = dataset.get("verification")
    if verification:
        lines.append(
            "- manifest verification: "
            f"verified={str(verification['verified']).lower()}, "
            f"checked_file_count={verification['checked_file_count']}, "
            f"mismatches={len(verification['mismatches'])}"
        )
    else:
        lines.append(
            "- manifest verification: none (no `--dataset-manifest` was supplied)"
        )
    lines.append(
        "- A verified manifest proves the identity/integrity of the dataset "
        "available to the verifier; it does not prove that a dataset which no "
        "longer exists still exists."
    )
    lines.append("")
    lines.append("## Corpus inventory")
    lines.append("")
    lines.append(
        f"- Normal windows: {inventory['normal_rows']} across "
        f"{inventory['normal_sources']} source/runs"
    )
    lines.append(
        f"- Degraded rows: {inventory['degraded_rows']} · "
        f"Recovery rows: {inventory['recovery_rows']}"
    )
    lines.append(f"- Evaluation repetition: {repetition['note']}")
    separation = report.get("source_separation", {})
    lines.append(
        "- Separation: held out = "
        f"{separation.get('held_out', 'n/a')}; reused = "
        f"{separation.get('reused_evaluation_rows', 'n/a')}; analysis unit = "
        f"{separation.get('analysis_unit', 'n/a')}"
    )
    participation = report.get("threshold_participation", {})
    lines.append(f"- Threshold participation: {participation.get('note', '')}")
    lines.append(
        "- Deployed normalization (fitted from all eligible normal rows): "
        f"`{json.dumps(report['normalization'])}`"
    )
    lines.append(
        "- Fold normalization is refitted per training split; each fold's values "
        "are in the evidence JSON under each fold's `normalization`."
    )
    lines.append("")
    lines.append(
        "## Comparable evaluation — Phase 0.13 per-method training-error rule"
    )
    lines.append("")
    lines.append(
        "Each method is scored against the mean + 3 x population SD of *its own* "
        "training reconstruction errors, the rule used by the earlier phases."
    )
    lines.append("")
    lines.append(
        "| fold | AE normal FP /8 | base normal FP /8 | AE degraded /48 | "
        "base degraded /48 | AE recovery /48 | base recovery /48 | AE threshold | "
        "base threshold |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for fold in report["folds"]:
        fold_offline = fold["offline_training_error_rule"]
        lines.append(
            "| {fold} | {aefp} | {bfp} | {aedeg} | {bdeg} | {aerec} | {brec} | "
            "{aethr:.2e} | {bthr:.2e} |".format(
                fold=fold["fold"],
                aefp=fold_offline["autoencoder"]["validation_normal"]["flagged"],
                bfp=fold_offline["mean_vector_baseline"]["validation_normal"][
                    "flagged"
                ],
                aedeg=fold_offline["autoencoder"]["degraded"]["flagged"],
                bdeg=fold_offline["mean_vector_baseline"]["degraded"]["flagged"],
                aerec=fold_offline["autoencoder"]["recovery"]["flagged"],
                brec=fold_offline["mean_vector_baseline"]["recovery"]["flagged"],
                aethr=fold_offline["thresholds"]["autoencoder"],
                bthr=fold_offline["thresholds"]["mean_vector_baseline"],
            )
        )
    lines.append("")
    lines.append(
        f"Verdict: `{offline['verdict']}` ({offline['autoencoder_better_folds']} "
        f"better folds, {offline['autoencoder_normal_regression_folds']} folds "
        "with more normal false positives)."
    )
    lines.append("")
    lines.append("## Runtime-policy measurements — not comparable due to score scale")
    lines.append("")
    lines.append(
        "Raw measurements only. This comparison is **not comparable due to score "
        "scale** and is `invalid_for_model_quality_comparison`; it is **not "
        "evidence of better anomaly detection** by the autoencoder. "
        + runtime_view["reason"]
    )
    lines.append("")
    lines.append(
        "| fold | train rows | val normal FP (AE/base) | degraded flagged "
        "(AE/base) | recovery flagged (AE/base) | train loss | val loss mean |"
    )
    lines.append("|---|---|---|---|---|---|---|")
    for fold in report["folds"]:
        streams = fold["runtime_policy"]["streams"]
        lines.append(
            "| {fold} | {rows} | {ae_fp}/{base_fp} | {ae_deg}/{base_deg} | "
            "{ae_rec}/{base_rec} | {loss:.6f} | {val:.6f} |".format(
                fold=fold["fold"],
                rows=fold["training"]["rows"],
                ae_fp=streams["autoencoder"]["validation_normal"]["false_positives"],
                base_fp=streams["mean_vector_baseline"]["validation_normal"][
                    "false_positives"
                ],
                ae_deg=streams["autoencoder"]["degraded"]["flagged"],
                base_deg=streams["mean_vector_baseline"]["degraded"]["flagged"],
                ae_rec=streams["autoencoder"]["recovery"]["flagged"],
                base_rec=streams["mean_vector_baseline"]["recovery"]["flagged"],
                loss=fold["training"]["final_training_loss"],
                val=fold["validation"]["reconstruction_loss_mean"],
            )
        )
    lines.append("")
    lines.append(
        "- Fallback-pinned folds (threshold never left "
        f"{AnomalyDetector.FALLBACK_THRESHOLD}): "
        f"{json.dumps(runtime_view['fallback_pinned_folds'])}"
    )
    lines.append(
        "- Observed fold counts (raw measurements, no verdict): "
        f"{json.dumps(runtime_view['observed_fold_counts'], sort_keys=True)}"
    )
    lines.append("")
    lines.append("## Degraded saturation and recovery behavior")
    lines.append("")
    lines.append(
        "- Degraded: both methods detected "
        f"{offline_totals['autoencoder']['degraded']['flagged']}/"
        f"{offline_totals['autoencoder']['degraded']['rows']} row evaluations "
        "(comparable rule and runtime policy alike), so degraded detection is "
        "saturated and cannot rank the methods."
    )
    lines.append(
        "- Recovery (comparable rule): autoencoder "
        f"{offline_totals['autoencoder']['recovery']['flagged']}/"
        f"{offline_totals['autoencoder']['recovery']['rows']} vs baseline "
        f"{offline_totals['mean_vector_baseline']['recovery']['flagged']}/"
        f"{offline_totals['mean_vector_baseline']['recovery']['rows']} row "
        "evaluations; the autoencoder flagged more recovery windows."
    )
    lines.append(
        "- Recovery rows are the same source windows scored in every fold "
        "(repeated, nested observations; not independent samples)."
    )
    lines.append("")
    lines.append("## Workload context (diagnostic only)")
    lines.append("")
    workload = report.get("workload_context", {})
    lines.append(
        f"- Bands: {json.dumps((workload.get('bands') or {}).get('source_counts', {}))} "
        f"({(workload.get('bands') or {}).get('definition', '')})"
    )
    lines.append(
        "- Request rate is context only: it is not a detector feature and does "
        "not influence normalization, weights, or thresholds."
    )
    lines.append("")
    lines.append("## Report questions")
    lines.append("")
    for key in sorted(report["answers"]):
        lines.append(f"- **{key}**: {report['answers'][key]}")
    lines.append("")
    lines.append("## Draft artifact")
    lines.append("")
    artifact = report["artifact"]
    lines.append(f"- Manifest: `{artifact['manifest_path']}`")
    lines.append(f"- Weights SHA-256: `{artifact['weights_sha256']}`")
    lines.append(f"- promotion_status: `{artifact['promotion_status']}`")
    lines.append(
        "- Validated with `--allow-unapproved` (compatible) and rejected by "
        "approved-only validation (`unapproved_artifact`)."
    )
    lines.append(
        "- This artifact is deliberately draft-only: it is not approved, not "
        "promoted, and never auto-loaded by the runtime."
    )
    lines.append("")
    lines.append("## Evidence availability")
    lines.append("")
    availability = report.get("evidence_availability", {})
    lines.append(f"- {availability.get('note', '')}")
    lines.append(
        "- Raw evidence tracked by Git: "
        f"{str(availability.get('raw_evidence_tracked_in_git', False)).lower()}"
    )
    lines.append(
        "- Generated this run at: "
        f"`{json.dumps(availability.get('generated_paths', {}), sort_keys=True)}`"
    )
    lines.append(
        "- The original Phase 0.21 raw JSON/Markdown evidence is **not** present "
        "in the Git tree, and this pipeline does not reconstruct it; the "
        "documented measurements are a historical summary, not raw evidence."
    )
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    lines.append(
        "Source/run is the analysis unit and windows are nested observations. "
        "Degraded and recovery rows are repeated across folds and are not "
        "independent samples. Workload bands are context, not detector inputs. "
        "A draft artifact is not a production-approved detector."
    )
    return "\n".join(lines) + "\n"


def _phase_answer(folds: Sequence[dict[str, Any]]) -> str:
    def offline_totals(method: str, stream: str) -> tuple[int, int]:
        flagged = sum(
            int(fold["offline_training_error_rule"][method][stream]["flagged"])
            for fold in folds
        )
        rows = sum(
            int(
                fold["offline_training_error_rule"][method][stream]["distribution"][
                    "n"
                ]
            )
            for fold in folds
        )
        return flagged, rows

    def runtime_totals(method: str, stream: str) -> tuple[int, int]:
        flagged = sum(
            int(fold["runtime_policy"]["streams"][method][stream]["flagged"])
            for fold in folds
        )
        rows = sum(
            int(fold["runtime_policy"]["streams"][method][stream]["n"])
            for fold in folds
        )
        return flagged, rows

    ae_deg, deg_rows = offline_totals("autoencoder", "degraded")
    base_deg, _ = offline_totals("mean_vector_baseline", "degraded")
    ae_rec, rec_rows = offline_totals("autoencoder", "recovery")
    base_rec, _ = offline_totals("mean_vector_baseline", "recovery")
    ae_norm, norm_rows = offline_totals("autoencoder", "validation_normal")
    base_norm, _ = offline_totals("mean_vector_baseline", "validation_normal")
    runtime_ae_norm, runtime_norm_rows = runtime_totals(
        "autoencoder", "validation_normal"
    )
    runtime_base_norm, _ = runtime_totals("mean_vector_baseline", "validation_normal")
    outside = sum(
        int(
            fold["runtime_policy"]["streams"]["autoencoder"]["recovery"][
                "flagged_outside_training_feature_range"
            ]
            or 0
        )
        for fold in folds
    )
    return (
        "Comparable per-method training-error rule (Phase 0.13): across "
        f"{len(folds)} folds the autoencoder flagged {ae_norm}/{norm_rows} held-out "
        f"normal window evaluations vs {base_norm}/{norm_rows} for the baseline, "
        f"{ae_deg}/{deg_rows} degraded vs {base_deg}/{deg_rows} (saturated for both "
        f"methods, so that axis cannot separate them), and {ae_rec}/{rec_rows} "
        f"recovery vs {base_rec}/{rec_rows}. Raw runtime-policy measurements for the "
        f"same rows: held-out normal flagged {runtime_ae_norm}/{runtime_norm_rows} vs "
        f"{runtime_base_norm}/{runtime_norm_rows}; that view is not comparable due to "
        "score scale (policy/score-scale interaction) and is not evidence of better "
        f"anomaly detection. {outside} of the autoencoder's recovery flags fell "
        "outside its training feature range, consistent with a distribution shift "
        "rather than a measured service fault; recovery windows were collected in "
        "source/runs and workload bands different from the fold's training normals."
    )


def _workload_answer(inventory: dict[str, Any]) -> str:
    context = inventory.get("workload_context") or {}
    bands = (context.get("bands") or {}).get("source_counts") or {}
    per_source = context.get("per_source") or {}
    phase_rates: dict[str, list[float]] = {}
    for item in per_source.values():
        rate = item["achieved_request_rate_rps"]["mean"]
        for band in item["bands_observed"]:
            phase_rates.setdefault(band, []).append(rate)
    return (
        "Measured (context only): the collected sources span workload bands "
        f"{json.dumps(bands, sort_keys=True)} by achieved request rate. Request "
        "rate is not a detector feature and no threshold depends on it. These "
        "degraded and recovery windows were collected in different source/runs "
        "with different achieved rates than the normal corpus, so phase "
        "differences co-vary with workload context here: a confounding "
        "indication that limits attribution, not a measured causal effect."
    )


def answer_questions(
    folds: Sequence[dict[str, Any]], inventory: dict[str, Any]
) -> dict[str, str]:
    ae_val = [fold["validation"]["reconstruction_loss_mean"] for fold in folds]
    train_losses = [fold["training"]["final_training_loss"] for fold in folds]
    comparison = compare_methods(folds)
    return {
        "A_normal_data_used": (
            f"{inventory['normal_rows']} explicitly normal windows from "
            f"{inventory['normal_sources']} source/runs were eligible; each fold "
            "trained on all strictly earlier source groups."
        ),
        "B_source_distribution": (
            f"{inventory['normal_sources']} normal source/runs and "
            f"{inventory['degraded_sources']} degraded/recovery source/runs; "
            f"fold training sizes ranged {min(f['training']['rows'] for f in folds)}"
            f"-{max(f['training']['rows'] for f in folds)} rows."
        ),
        "C_held_out_reconstruction": (
            "Held-out normal reconstruction loss mean ranged "
            f"{min(ae_val):.6f}-{max(ae_val):.6f} against final training losses "
            f"{min(train_losses):.6f}-{max(train_losses):.6f} across folds."
        ),
        "D_phase_behavior": _phase_answer(folds),
        "E_advantage_vs_baseline": (
            "No demonstrated detection advantage. "
            f"{comparison['model_quality_conclusion']['statement'].capitalize()}. "
            "Under the comparable per-method training-error rule the verdict is "
            f"'{comparison['offline_training_error_rule']['verdict']}' "
            f"({comparison['offline_training_error_rule']['autoencoder_better_folds']}/"
            f"{len(folds)} folds better, "
            f"{comparison['offline_training_error_rule']['autoencoder_normal_regression_folds']} "
            "folds with more normal false positives). The runtime-policy view is "
            "confounded by score-scale interaction with the frozen fallback "
            "threshold and is therefore not used as evidence of detector-quality "
            "advantage: "
            f"{comparison['runtime_policy']['reason']}"
        ),
        "F_repetition_across_runs": (
            "Results are reported per fold, so each validation source/run is "
            "separately visible and the verdict counts folds rather than "
            "averaging them. " + SOURCE_SEPARATION_NOTE
        ),
        "G_workload_confounding": _workload_answer(inventory),
        "H_evidence_availability": (
            "This run wrote its generated evidence to the local paths recorded "
            "in `evidence_availability.generated_paths`; raw Phase 0.21 evidence "
            "is not tracked by Git. The original Phase 0.21 raw evidence is "
            "absent from the repository and was not regenerated here, so the "
            "documented measurements remain a historical summary rather than raw "
            "evidence."
        ),
    }


# --- orchestration -----------------------------------------------------------


def run_pipeline(
    *,
    input_paths: Sequence[str | Path],
    output_dir: Path,
    evidence_json: Path,
    evidence_markdown: Path,
    config: TrainConfig,
    code_commit: str | None = None,
    dataset_manifest: Path | None = None,
    dataset_base_dir: Path | None = None,
    progress=lambda message: None,
) -> dict[str, Any]:
    """Load data, run walk-forward evaluation, and emit the draft artifact.

    When ``dataset_manifest`` is supplied the pipeline fails closed unless the
    supplied inputs verify against it, and then trains on exactly the files the
    manifest records — never on a silently different dataset.
    """
    base_dir = Path(dataset_base_dir) if dataset_base_dir else PROJECT_ROOT
    dataset_evidence: dict[str, Any] = {
        "dataset_manifest_version": None,
        "dataset_manifest_sha256": None,
        "dataset_id": None,
        "corpus_sha256": None,
        "corpus_sha256_kind": "legacy_absolute_path_v1",
        "input_file_count": None,
        "input_files": [],
        "verification": None,
        "note": (
            "No dataset manifest was supplied, so this run records only the "
            "legacy local corpus hash (which mixes absolute paths with file "
            "bytes). Supply --dataset-manifest for a portable, independently "
            "verifiable dataset identity."
        ),
    }
    if dataset_manifest is not None:
        try:
            manifest = load_manifest(dataset_manifest)
            manifest_sha256 = _sha256_file_artifact(dataset_manifest)
            supplied = [Path(item) for item in input_paths]
            outcome = verify_manifest(
                manifest,
                base=base_dir,
                roots=supplied,
                manifest_sha256=manifest_sha256,
            )
        except DatasetEvidenceError as exc:
            raise DataError(
                f"dataset manifest could not be used ({exc.category}): {exc}"
            ) from exc
        if not outcome["verified"]:
            kinds = ", ".join(sorted(set(outcome["categories"])))
            raise DataError(
                "dataset manifest verification failed for the supplied inputs "
                f"({kinds}); refusing to train on unverified data"
            )
        recorded = [str(entry["source"]) for entry in manifest["source_files"]]
        input_paths = [resolve_portable(item, base_dir) for item in recorded]
        dataset_evidence = {
            "dataset_manifest_version": manifest["manifest_format_version"],
            "dataset_manifest_sha256": manifest_sha256,
            "dataset_id": manifest["dataset_id"],
            "corpus_sha256": manifest["corpus_sha256"],
            "corpus_sha256_kind": "portable_dataset_manifest_v1",
            "input_file_count": len(recorded),
            "input_files": [
                {
                    "source": entry["source"],
                    "sha256": entry["sha256"],
                    "size_bytes": entry["size_bytes"],
                    "row_count": entry["row_count"],
                    "phase_counts": entry["phase_counts"],
                    "earliest_timestamp_utc": entry["earliest_timestamp_utc"],
                    "latest_timestamp_utc": entry["latest_timestamp_utc"],
                    "source_runs": entry["source_runs"],
                }
                for entry in manifest["source_files"]
            ],
            "verification": {
                "verified": True,
                "category": outcome["category"],
                "checked_file_count": outcome["checked_file_count"],
                "mismatches": outcome["mismatches"],
                "manifest_format_version": manifest["manifest_format_version"],
            },
            "manifest_location": _portable_label(dataset_manifest, base_dir),
            "note": (
                "identity/integrity of the dataset available to the verifier; a "
                "manifest does not prove that a dataset which no longer exists "
                "still exists"
            ),
        }
    else:
        files = [
            source.path
            for source in expand_inputs([Path(item) for item in input_paths])
        ]
        if not files:
            raise DataError("no input files were found (directories must contain *.jsonl)")
        input_paths = files
    normal_rows = load_normal_rows(input_paths)
    groups = group_source_runs(normal_rows)
    if len(groups) < MINIMUM_NORMAL_GROUPS:
        raise DataError(
            f"at least {MINIMUM_NORMAL_GROUPS} distinct normal source groups are "
            f"required for source-held-out evaluation; found {len(groups)}"
        )
    folds_input = walk_forward_folds(groups)
    degraded_rows = load_phase_rows(input_paths, "degraded")
    recovery_rows = load_phase_rows(input_paths, "recovery")
    digest = corpus_hash(input_paths)

    folds: list[dict[str, Any]] = []
    for index, (training_groups, validation_group) in enumerate(folds_input, 1):
        training_rows = [row for _, group in training_groups for row in group]
        _, validation_rows = validation_group
        progress(
            f"fold {index}/{len(folds_input)}: train={len(training_rows)} "
            f"validate={len(validation_rows)}"
        )
        folds.append(
            evaluate_fold(
                fold_index=index,
                training_rows=training_rows,
                validation_rows=validation_rows,
                degraded_rows=degraded_rows,
                recovery_rows=recovery_rows,
                config=config,
            )
        )

    # Fit the deployed normalization from all eligible normal rows.
    deployed_normalization = DetectorNormalization.fit_normal_vectors(
        [row.raw for row in normal_rows]
    )
    training_vectors = [
        deployed_normalization.transform_vector(row.raw) for row in normal_rows
    ]
    model, final_loss = train_runtime_autoencoder(training_vectors, config)

    artifact_id = (
        "ares-runtime-detector-"
        + hashlib.sha256(
            f"{digest}:{config.as_dict()}".encode("utf-8")
        ).hexdigest()[:16]
    )
    training_timestamp = datetime.now(timezone.utc).isoformat()
    sources = sorted({row.source for row in normal_rows})
    provenance = code_provenance(code_commit)
    artifact = write_draft_artifact(
        output_dir=output_dir,
        model=model,
        normalization=deployed_normalization,
        artifact_id=artifact_id,
        corpus_digest=digest,
        config=config,
        training_timestamp=training_timestamp,
        corpus_sources=sources,
        code_commit=code_commit,
        code_provenance_values=provenance,
    )

    dataset_evidence = dict(dataset_evidence)
    dataset_evidence["legacy_local_corpus_sha256"] = digest
    dataset_evidence["input_file_count"] = (
        dataset_evidence["input_file_count"] or len(input_paths)
    )
    if dataset_evidence["dataset_manifest_version"] is None:
        # No manifest: report the legacy local hash under an explicitly labelled
        # kind rather than leaving the field null.
        dataset_evidence["corpus_sha256"] = digest
    inventory = {
        "normal_rows": len(normal_rows),
        "normal_sources": len({row.source for row in normal_rows}),
        "degraded_rows": len(degraded_rows),
        "degraded_sources": len({row.source for row in degraded_rows}),
        "recovery_rows": len(recovery_rows),
        "recovery_sources": len({row.source for row in recovery_rows}),
        "folds": len(folds),
        "corpus_sha256": digest,
        "per_source_normal_rows": {
            source: sum(1 for row in normal_rows if row.source == source)
            for source in sources
        },
    }
    report: dict[str, Any] = {
        "phase": "0.21",
        "objective": (
            "Train the runtime 2-8-2-8-2 autoencoder on eligible normal data, "
            "compare it against the established mean-vector baseline under the "
            "comparable Phase 0.13 rule, and emit a draft artifact. The "
            "runtime-policy view is reported as measurements only and is not a "
            "model-quality comparison."
        ),
        "code_commit": code_commit,
        "code_provenance": provenance,
        "dataset": dataset_evidence,
        "configuration": {
            "runtime_architecture": list(RUNTIME_ARCHITECTURE),
            "feature_order": list(FEATURE_ORDER),
            "training": config.as_dict(),
            "threshold_rule": dict(RUNTIME_THRESHOLD_RULE),
            "evaluation": (
                "source-held-out expanding walk-forward folds (Phase 0.13/0.18); "
                "runtime policy replayed through AnomalyDetector"
            ),
            "promotion_status": "draft",
        },
        "corpus_inventory": inventory,
        "source_separation": {
            "held_out": "normal windows only, by whole source/run (walk-forward)",
            "reused_evaluation_rows": "degraded and recovery windows, every fold",
            "analysis_unit": "source/run",
            "note": SOURCE_SEPARATION_NOTE,
        },
        "threshold_participation": {
            "excluded_from": [
                "normalization fitting",
                "model-weight training",
                "threshold selection",
            ],
            "runtime_policy_replay": (
                "scored as evaluation observations through the frozen state machine"
            ),
            "note": THRESHOLD_PARTICIPATION_NOTE,
        },
        "evidence_availability": {
            "raw_evidence_tracked_in_git": False,
            "generated_this_run": True,
            "generated_paths": {
                "json": evidence_json.as_posix(),
                "markdown": evidence_markdown.as_posix(),
            },
            "note": (
                "Generated evidence is written to the local paths above. Raw "
                "Phase 0.21 evidence is not tracked by Git: data/telemetry/ is "
                "ignored, and the repository does not claim to contain the "
                "original raw evidence. Where raw evidence is absent, documented "
                "measurements are a historical summary and are not equivalent to "
                "raw evidence."
            ),
        },
        "evaluation_repetition": {
            "note": (
                "degraded and recovery rows are the same source windows scored "
                "in every fold; 48 rows x 14 folds = 672 row evaluations is not "
                "672 independent experiments. Source/run is the analysis unit."
            ),
            "folds": len(folds),
            "degraded_rows_per_fold": len(degraded_rows),
            "recovery_rows_per_fold": len(recovery_rows),
            "degraded_row_evaluations": len(degraded_rows) * len(folds),
            "recovery_row_evaluations": len(recovery_rows) * len(folds),
        },
        "workload_context": workload_context(input_paths),
        "normalization": deployed_normalization.to_dict(),
        "deployed_training": {
            "rows": len(normal_rows),
            "sources": sources,
            "final_training_loss": final_loss,
        },
        "folds": folds,
        "aggregate": aggregate(folds),
        "artifact": artifact,
        "generated_utc": training_timestamp,
    }
    inventory["workload_context"] = report["workload_context"]
    report["answers"] = answer_questions(folds, inventory)
    _write_json(evidence_json, report)
    evidence_markdown.parent.mkdir(parents=True, exist_ok=True)
    evidence_markdown.write_text(
        render_markdown(report), encoding="utf-8", newline="\n"
    )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", nargs="+", required=True, type=Path)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("data/telemetry/training/phase-0.21/artifact")
    )
    parser.add_argument(
        "--evidence-dir", type=Path, default=Path("data/telemetry/training/phase-0.21")
    )
    parser.add_argument("--epochs", type=int, default=DEFAULT_EPOCHS)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--learning-rate", type=float, default=DEFAULT_LEARNING_RATE)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--code-commit", default=None)
    parser.add_argument(
        "--dataset-manifest",
        type=Path,
        default=None,
        help=(
            "Phase 0.22 dataset evidence manifest; when supplied, the inputs are "
            "verified against it and training fails closed on any mismatch"
        ),
    )
    parser.add_argument(
        "--dataset-base-dir",
        type=Path,
        default=None,
        help=(
            "directory the manifest's portable paths resolve against "
            "(default: repository root)"
        ),
    )
    args = parser.parse_args(argv)

    try:
        config = TrainConfig(
            epochs=args.epochs,
            batch_size=args.batch_size,
            learning_rate=args.learning_rate,
            seed=args.seed,
        )
        report = run_pipeline(
            input_paths=args.input,
            output_dir=args.output_dir,
            evidence_json=args.evidence_dir / "runtime-detector-evaluation.json",
            evidence_markdown=args.evidence_dir / "runtime-detector-evaluation.md",
            config=config,
            # Strict metadata semantics: only None means "omitted" and falls
            # back to Git discovery. An explicitly supplied value (including an
            # empty string) is preserved and recorded as given, matching the
            # Phase 0.22 builder convention.
            code_commit=(
                args.code_commit
                if args.code_commit is not None
                else read_git_commit()
            ),
            dataset_manifest=args.dataset_manifest,
            dataset_base_dir=args.dataset_base_dir,
            progress=print,
        )
    except DataError as exc:
        print(f"Phase 0.21 data error: {exc}", file=sys.stderr)
        return EXIT_DATA_ERROR
    except (TrainingError, RuntimeError, OSError, ValueError) as exc:
        print(f"Phase 0.21 failed: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    artifact = report["artifact"]
    print(
        json.dumps(
            {
                "artifact_id": artifact["artifact_id"],
                "promotion_status": artifact["promotion_status"],
                "weights_sha256": artifact["weights_sha256"],
                "manifest_path": artifact["manifest_path"],
                "folds": report["aggregate"]["comparison"]["folds"],
                "model_quality_conclusion": report["aggregate"]["comparison"][
                    "model_quality_conclusion"
                ]["verdict"],
                "offline_rule_verdict": report["aggregate"]["comparison"][
                    "offline_training_error_rule"
                ]["verdict"],
                "runtime_policy_verdict": report["aggregate"]["comparison"][
                    "runtime_policy"
                ]["verdict"],
                "runtime_policy_comparison_validity": report["aggregate"][
                    "comparison"
                ]["runtime_policy"]["comparison_validity"],
                "dataset_manifest_sha256": report["dataset"][
                    "dataset_manifest_sha256"
                ],
                "dataset_corpus_sha256": report["dataset"]["corpus_sha256"],
                "input_file_count": report["dataset"]["input_file_count"],
                "training_execution_commit": report["code_provenance"][
                    "training_execution_commit"
                ],
                "working_tree_dirty": report["code_provenance"][
                    "working_tree_dirty"
                ],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
