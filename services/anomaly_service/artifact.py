"""Strict, versioned contract for detector artifacts and its safe runtime loader.

Phase 0.20 closes the gap between research/evaluation artifacts and the runtime
anomaly service. The runtime detector accepts exactly one feature contract
(``avg_latency_ms``, ``error_rate_pct``) and exactly one architecture
(``2 -> 8 -> 2 -> 8 -> 2``); the experimental training path used a different
latent architecture (``2 -> 4 -> 1 -> 4 -> 2``). Those architectures are **not**
reconciled here and no weights are promoted: this module only defines the
boundary an explicitly approved future artifact must satisfy.

An artifact is a JSON manifest plus a PyTorch weights file:

    manifest.json   versioned contract metadata (this module's dataclass)
    weights.pt      torch.save() of a raw ``OrderedDict[str, Tensor]`` state dict

The loader is fail-closed and never falls back to a mismatched model. Checks run
in a fixed order and any failure raises an :class:`ArtifactError` subclass:

    1. manifest file exists and parses as JSON
    2. manifest schema and format version are supported
    3. ``feature_order`` equals the frozen runtime order exactly
    4. ``architecture`` equals the runtime architecture exactly
    5. ``normalization`` reuses ``DetectorNormalization.from_dict``
    6. ``threshold_rule`` equals the runtime threshold policy exactly
    7. ``training_provenance`` is present and well formed
    8. ``promotion_status`` is explicitly ``approved`` (before any weights bytes
       are read, so an unapproved artifact is rejected without touching them)
    9. the weights file exists and its SHA-256 matches the manifest
   10. the state dict loads strictly into the runtime model and is finite

``AnomalyDetector.load_artifact`` is the only runtime entry point and requires an
explicitly configured manifest path. Nothing here auto-loads, auto-tunes, or
promotes anything.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from services.anomaly_service.normalization import DetectorNormalization
from services.anomaly_service.schemas import FEATURE_ORDER

if TYPE_CHECKING:  # Imported lazily at run time to avoid a module import cycle.
    from services.anomaly_service.model import MetricAutoencoder

# --- frozen contract ---------------------------------------------------------

ARTIFACT_FORMAT_VERSION = 1

#: The only model type the runtime can serve.
SUPPORTED_MODEL_TYPES = ("metric_autoencoder",)

#: Runtime architecture: input 2, hidden 8, latent 2, hidden 8, output 2.
RUNTIME_ARCHITECTURE = (2, 8, 2, 8, 2)

#: Frozen feature contract, re-exported so callers cannot invent a second order.
RUNTIME_FEATURE_ORDER = tuple(FEATURE_ORDER)

PROMOTION_STATUS_APPROVED = "approved"
KNOWN_PROMOTION_STATUSES = ("draft", "candidate", "approved", "rejected")

DEFAULT_WEIGHTS_FILENAME = "weights.pt"

#: Upper bound on the process-local dynamic-baseline window (Phase 0.20 contract).
RUNTIME_BASELINE_MAX_OBSERVATIONS = 1000

#: Threshold policy the runtime detector implements. An artifact that declares
#: any other rule is rejected rather than silently served with runtime defaults.
RUNTIME_THRESHOLD_RULE: dict[str, Any] = {
    "kind": "dynamic_baseline",
    "statistic": "mean_plus_multiplier_times_population_stdev",
    "warmup_samples": 50,
    "fallback_threshold": 0.5,
    "multiplier": 3.0,
    "baseline_update": "sub_threshold_only",
    "max_observations": RUNTIME_BASELINE_MAX_OBSERVATIONS,
}

MANIFEST_REQUIRED_KEYS = (
    "format_version",
    "artifact_id",
    "model_type",
    "architecture",
    "feature_order",
    "normalization",
    "threshold_rule",
    "promotion_status",
    "training_provenance",
    "weights_sha256",
)

MANIFEST_OPTIONAL_KEYS = ("weights_file",)


class ArtifactError(RuntimeError):
    """Base class for every artifact rejection; the loader never falls back."""

    category = "artifact_error"


class ArtifactManifestError(ArtifactError):
    """Missing, unreadable, malformed, or unsupported manifest."""

    category = "malformed_manifest"


class ArtifactCompatibilityError(ArtifactError):
    """A declared contract does not match the runtime model or policy."""

    category = "incompatible_artifact"


class ArtifactIntegrityError(ArtifactError):
    """Weights are missing, corrupt, unreadable, or fail the hash check."""

    category = "integrity_failure"


class ArtifactPromotionError(ArtifactError):
    """The artifact is not explicitly approved for runtime promotion."""

    category = "unapproved_artifact"


# --- manifest ----------------------------------------------------------------


def _require_exact_keys(values: Mapping[str, Any], *, where: str) -> None:
    keys = set(values)
    missing = [key for key in MANIFEST_REQUIRED_KEYS if key not in keys]
    unknown = sorted(keys - set(MANIFEST_REQUIRED_KEYS) - set(MANIFEST_OPTIONAL_KEYS))
    if missing:
        raise ArtifactManifestError(f"{where}: missing required keys {missing}")
    if unknown:
        raise ArtifactManifestError(f"{where}: unknown keys {unknown}")


def _require_non_empty_str(values: Mapping[str, Any], key: str, *, where: str) -> str:
    value = values.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ArtifactManifestError(f"{where}: '{key}' must be a non-empty string")
    return value


def _require_json_object(values: Mapping[str, Any], key: str, *, where: str) -> dict:
    value = values.get(key)
    if not isinstance(value, dict) or not value:
        raise ArtifactManifestError(f"{where}: '{key}' must be a non-empty object")
    return dict(value)


def _validate_provenance(provenance: dict, *, where: str) -> None:
    """Provenance must identify its source and creation time; nothing more."""
    source = provenance.get("source")
    if not isinstance(source, str) or not source.strip():
        raise ArtifactManifestError(
            f"{where}: training_provenance.source must be a non-empty string"
        )
    created = provenance.get("created_utc")
    if not isinstance(created, str) or not created.strip():
        raise ArtifactManifestError(
            f"{where}: training_provenance.created_utc must be an ISO-8601 string"
        )
    try:
        parsed = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ArtifactManifestError(
            f"{where}: training_provenance.created_utc is not ISO-8601"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ArtifactManifestError(
            f"{where}: training_provenance.created_utc must include a timezone"
        )


@dataclass(frozen=True)
class DetectorArtifactManifest:
    """Versioned metadata that must accompany future detector weights."""

    format_version: int
    artifact_id: str
    model_type: str
    architecture: tuple[int, ...]
    feature_order: tuple[str, ...]
    normalization: DetectorNormalization
    threshold_rule: dict[str, Any] = field(hash=False)
    promotion_status: str
    training_provenance: dict[str, Any] = field(hash=False)
    weights_sha256: str
    weights_file: str = DEFAULT_WEIGHTS_FILENAME

    def __post_init__(self) -> None:
        where = f"artifact {self.artifact_id!r}"
        if self.format_version != ARTIFACT_FORMAT_VERSION:
            raise ArtifactManifestError(
                f"{where}: unsupported manifest format_version "
                f"{self.format_version!r}; runtime supports "
                f"{ARTIFACT_FORMAT_VERSION}"
            )
        if not isinstance(self.artifact_id, str) or not self.artifact_id.strip():
            raise ArtifactManifestError(f"{where}: artifact_id must be non-empty")
        if self.model_type not in SUPPORTED_MODEL_TYPES:
            raise ArtifactCompatibilityError(
                f"{where}: model_type {self.model_type!r} is not supported by the "
                f"runtime (supported: {list(SUPPORTED_MODEL_TYPES)})"
            )
        if not isinstance(self.architecture, tuple):
            raise ArtifactManifestError(f"{where}: architecture must be a list")
        if tuple(self.architecture) != RUNTIME_ARCHITECTURE:
            raise ArtifactCompatibilityError(
                f"{where}: architecture {list(self.architecture)} does not match "
                f"the runtime model {list(RUNTIME_ARCHITECTURE)}"
            )
        if tuple(self.feature_order) != RUNTIME_FEATURE_ORDER:
            raise ArtifactCompatibilityError(
                f"{where}: feature_order {list(self.feature_order)} does not match "
                f"the frozen detector contract {list(RUNTIME_FEATURE_ORDER)}"
            )
        if not isinstance(self.normalization, DetectorNormalization):
            raise ArtifactCompatibilityError(
                f"{where}: normalization must be a DetectorNormalization"
            )
        if dict(self.threshold_rule) != RUNTIME_THRESHOLD_RULE:
            raise ArtifactCompatibilityError(
                f"{where}: threshold_rule does not match the runtime threshold "
                f"policy; expected {RUNTIME_THRESHOLD_RULE}, "
                f"got {dict(self.threshold_rule)}"
            )
        _validate_provenance(dict(self.training_provenance), where=where)
        if self.promotion_status not in KNOWN_PROMOTION_STATUSES:
            raise ArtifactPromotionError(
                f"{where}: promotion_status {self.promotion_status!r} is not a known "
                f"status {list(KNOWN_PROMOTION_STATUSES)}"
            )
        digest = self.weights_sha256
        if not isinstance(digest, str) or len(digest) != 64:
            raise ArtifactManifestError(
                f"{where}: weights_sha256 must be a 64-character hex digest"
            )
        if any(character not in "0123456789abcdef" for character in digest):
            raise ArtifactManifestError(
                f"{where}: weights_sha256 must be lowercase hexadecimal"
            )
        weights_file = self.weights_file
        if not isinstance(weights_file, str) or not weights_file.strip():
            raise ArtifactManifestError(f"{where}: weights_file must be non-empty")
        candidate = Path(weights_file)
        if candidate.is_absolute() or candidate.name != weights_file:
            raise ArtifactManifestError(
                f"{where}: weights_file must be a plain filename next to the "
                "manifest, not a path"
            )

    def require_approved(self) -> None:
        """Reject anything that is not explicitly approved for promotion."""
        if self.promotion_status != PROMOTION_STATUS_APPROVED:
            raise ArtifactPromotionError(
                f"artifact {self.artifact_id!r} promotion_status is "
                f"{self.promotion_status!r}; only "
                f"{PROMOTION_STATUS_APPROVED!r} artifacts may be loaded"
            )

    def resolve_weights_path(self, manifest_path: Path) -> Path:
        """Weights live next to the manifest unless the caller overrides them."""
        return Path(manifest_path).parent / self.weights_file

    def safe_metadata(self) -> dict[str, Any]:
        """Metadata safe to expose publicly: no paths, no provenance payloads."""
        return {
            "artifact_id": self.artifact_id,
            "format_version": self.format_version,
            "model_type": self.model_type,
            "architecture": list(self.architecture),
            "feature_order": list(self.feature_order),
            "promotion_status": self.promotion_status,
            "weights_sha256": self.weights_sha256,
        }

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready manifest; normalization reuses its own serializer."""
        return {
            "format_version": self.format_version,
            "artifact_id": self.artifact_id,
            "model_type": self.model_type,
            "architecture": list(self.architecture),
            "feature_order": list(self.feature_order),
            "normalization": self.normalization.to_dict(),
            "threshold_rule": dict(self.threshold_rule),
            "promotion_status": self.promotion_status,
            "training_provenance": dict(self.training_provenance),
            "weights_sha256": self.weights_sha256,
            "weights_file": self.weights_file,
        }

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> DetectorArtifactManifest:
        """Strictly parse a manifest mapping; never coerces or fills defaults."""
        if not isinstance(values, Mapping):
            raise ArtifactManifestError("manifest must be a JSON object")
        _require_exact_keys(values, where="manifest")
        format_version = values["format_version"]
        if type(format_version) is not int:
            raise ArtifactManifestError("manifest: format_version must be an integer")
        architecture = values["architecture"]
        if not isinstance(architecture, list) or not all(
            type(layer) is int for layer in architecture
        ):
            raise ArtifactManifestError(
                "manifest: architecture must be a list of integers"
            )
        feature_order = values["feature_order"]
        if not isinstance(feature_order, list):
            raise ArtifactManifestError("manifest: feature_order must be a list")
        normalization = values["normalization"]
        if not isinstance(normalization, Mapping):
            raise ArtifactManifestError("manifest: normalization must be an object")
        try:
            parsed_normalization = DetectorNormalization.from_dict(dict(normalization))
        except ValueError as exc:
            raise ArtifactCompatibilityError(
                f"manifest: invalid normalization parameters: {exc}"
            ) from exc
        threshold_rule = _require_json_object(values, "threshold_rule", where="manifest")
        provenance = _require_json_object(
            values, "training_provenance", where="manifest"
        )
        weights_file = values.get("weights_file", DEFAULT_WEIGHTS_FILENAME)
        return cls(
            format_version=format_version,
            artifact_id=_require_non_empty_str(values, "artifact_id", where="manifest"),
            model_type=_require_non_empty_str(values, "model_type", where="manifest"),
            architecture=tuple(architecture),
            feature_order=tuple(feature_order),
            normalization=parsed_normalization,
            threshold_rule=threshold_rule,
            promotion_status=_require_non_empty_str(
                values, "promotion_status", where="manifest"
            ),
            training_provenance=provenance,
            weights_sha256=_require_non_empty_str(
                values, "weights_sha256", where="manifest"
            ),
            weights_file=weights_file,
        )


@dataclass(frozen=True)
class LoadedDetectorArtifact:
    """A validated artifact: manifest plus a runtime-ready model and normalization."""

    manifest: DetectorArtifactManifest
    model: MetricAutoencoder
    normalization: DetectorNormalization
    weights_path: str


# --- helpers -----------------------------------------------------------------


def sha256_file(path: str | Path) -> str:
    """Streaming SHA-256 of a file's bytes."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(manifest_path: str | Path) -> DetectorArtifactManifest:
    """Read and strictly validate a manifest file (steps 1-2 and 3-7 above)."""
    path = Path(manifest_path)
    if not path.is_file():
        raise ArtifactManifestError(f"manifest file not found: {path}")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ArtifactManifestError(f"manifest file is not readable: {path}") from exc
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ArtifactManifestError(f"manifest is not valid JSON: {exc}") from exc
    if not isinstance(values, Mapping):
        raise ArtifactManifestError("manifest must be a JSON object")
    return DetectorArtifactManifest.from_dict(values)


def verify_weights_sha256(weights_path: str | Path, expected_sha256: str) -> None:
    """Reject missing, unreadable, or modified weights before loading them."""
    path = Path(weights_path)
    if not path.is_file():
        raise ArtifactIntegrityError(f"weights file not found: {path}")
    try:
        observed = sha256_file(path)
    except OSError as exc:
        raise ArtifactIntegrityError(f"weights file is not readable: {path}") from exc
    if observed != expected_sha256:
        raise ArtifactIntegrityError(
            f"weights SHA-256 mismatch: manifest declares {expected_sha256}, "
            f"file is {observed}"
        )


def _load_state_dict(weights_path: Path) -> Mapping[str, Any]:
    """Load a raw state-dict payload; a wrapped or junk file is rejected."""
    import torch

    try:
        # weights_only=True refuses arbitrary pickle payloads from a weights file.
        payload = torch.load(weights_path, map_location="cpu", weights_only=True)
    except Exception as exc:  # Any decode failure means the artifact is corrupt.
        raise ArtifactIntegrityError(
            f"weights file is not a loadable PyTorch state dict: {exc}"
        ) from exc
    if not isinstance(payload, Mapping) or not payload:
        raise ArtifactIntegrityError(
            "weights payload must be a non-empty state dict mapping"
        )
    for name, tensor in payload.items():
        if not isinstance(name, str):
            raise ArtifactIntegrityError("state dict keys must be strings")
        if not isinstance(tensor, torch.Tensor):
            raise ArtifactIntegrityError(
                f"state dict entry {name!r} is not a tensor"
            )
        if not bool(torch.isfinite(tensor).all()):
            raise ArtifactIntegrityError(
                f"state dict entry {name!r} contains non-finite values"
            )
    return payload


def _build_runtime_model(architecture: tuple[int, ...]) -> MetricAutoencoder:
    from services.anomaly_service.model import MetricAutoencoder

    if len(architecture) != 5:
        raise ArtifactCompatibilityError(
            f"unsupported architecture {list(architecture)}"
        )
    return MetricAutoencoder(
        input_dim=architecture[0], latent_dim=architecture[2]
    )


def load_detector_artifact(
    *,
    manifest_path: str | Path,
    weights_path: str | Path | None = None,
    require_approved: bool = True,
) -> LoadedDetectorArtifact:
    """Validate one artifact and return a runtime-ready model, or raise.

    ``require_approved`` defaults to True; the validation CLI may set it to False
    only to inspect a draft artifact's compatibility, never to serve it. This
    function never mutates the caller's detector and never falls back to a
    partially matching model.
    """
    manifest = load_manifest(manifest_path)
    if require_approved:
        manifest.require_approved()
    resolved_weights = (
        Path(weights_path)
        if weights_path is not None
        else manifest.resolve_weights_path(Path(manifest_path))
    )
    verify_weights_sha256(resolved_weights, manifest.weights_sha256)
    payload = _load_state_dict(resolved_weights)
    model = _build_runtime_model(manifest.architecture)
    try:
        model.load_state_dict(payload, strict=True)
    except Exception as exc:
        raise ArtifactCompatibilityError(
            f"state dict is not compatible with the runtime model "
            f"{list(RUNTIME_ARCHITECTURE)}: {exc}"
        ) from exc
    model.eval()
    return LoadedDetectorArtifact(
        manifest=manifest,
        model=model,
        normalization=manifest.normalization,
        weights_path=str(resolved_weights),
    )


def artifact_status_payload(
    manifest: DetectorArtifactManifest | None,
) -> dict[str, Any] | None:
    """Public metadata for the status endpoint; never a filesystem path."""
    return None if manifest is None else manifest.safe_metadata()
