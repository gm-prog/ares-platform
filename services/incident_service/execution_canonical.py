"""ARES-CANONICAL-JSON-V1: the versioned canonicalization contract.

Phase 0.28 execution-domain hashes (proposal, parameters, request payload,
approval binding, verification, audit content, idempotency) use this helper.
It is pure: no I/O, no clock, no configuration.

This module deliberately does *not* replace the Phase 0.25 evidence, Phase 0.26
investigation, or Phase 0.27 remediation-plan serialization. Those phases keep
their own declared formats and hashes; a proposal binds their exact digests.

Rules, in order:

* output is UTF-8 JSON;
* strings are normalized to NFC, and object keys that collide after
  normalization are rejected rather than silently merged;
* object keys are lexicographically sorted after normalization; array order is
  preserved;
* contract defaults are materialized before hashing (callers hash validated
  contract models, not partially-populated payloads), and an explicit ``null``
  stays distinct from an omitted key;
* enums are plain declared strings in these contracts, so they serialize as
  their exact values;
* timestamps must be timezone-aware and are rendered in one fixed-width
  RFC 3339 UTC form ending in ``Z``;
* integers are allowed; binary floating-point values (including NaN and
  infinities) are rejected because operation-defining quantities must be
  bounded integers in declared units or canonical decimal strings;
* encoding is compact with no insignificant whitespace;
* the canonicalization version, record type, and contract version are part of
  the hash domain-separation prefix.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

#: Canonicalization format name. A future change requires a new version string
#: and a new module-level contract, never an in-place reinterpretation.
CANONICAL_JSON_VERSION = "ARES-CANONICAL-JSON-V1"

#: Numeric version of the canonicalization contract, for domain separation.
CANONICAL_JSON_VERSION_NUMBER = 1

#: Bounded record-type token used in the domain-separation prefix.
MAX_RECORD_TYPE_LENGTH = 64

_RECORD_TYPE_EXTRA_CHARACTERS = frozenset("-_.:")


class CanonicalizationError(ValueError):
    """The value cannot be represented by ARES-CANONICAL-JSON-V1.

    Raised for floats (including NaN/infinity), unsupported types, naive or
    invalid timestamps, non-string object keys, and normalized-key collisions.
    Callers must fail closed rather than serializing the offending value.
    """


def _is_bounded_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_record_type(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if len(value) > MAX_RECORD_TYPE_LENGTH:
        return False
    first = value[0]
    if not (first.isascii() and first.islower()):
        return False
    return all(
        (
            character.isascii()
            and (character.islower() or character.isdigit())
        )
        or character in _RECORD_TYPE_EXTRA_CHARACTERS
        for character in value
    )


def format_canonical_timestamp(value: datetime, path: str = "<root>") -> str:
    """Render an aware timestamp as fixed-width RFC 3339 UTC ending in ``Z``."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise CanonicalizationError(
            f"{path} must be a timezone-aware timestamp, not a naive datetime"
        )
    utc = value.astimezone(timezone.utc)
    return (
        f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
        f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}"
        f".{utc.microsecond:06d}Z"
    )


def normalize_value(value: Any, path: str = "<root>") -> Any:
    """Return the canonical, fully normalized representation of ``value``."""
    if value is None or isinstance(value, bool):
        return value
    if _is_bounded_int(value):
        return value
    if isinstance(value, float):
        raise CanonicalizationError(
            f"{path} is a binary floating-point value; canonical execution "
            "contracts permit only integers or canonical decimal strings"
        )
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, datetime):
        return format_canonical_timestamp(value, path)
    if isinstance(value, BaseModel):
        return normalize_value(value.model_dump(mode="python"), path)
    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalizationError(
                    f"{path} has a non-string object key of type "
                    f"{type(key).__name__}"
                )
            normalized_key = unicodedata.normalize("NFC", key)
            if normalized_key in normalized:
                raise CanonicalizationError(
                    f"{path} has object keys that collide after NFC "
                    f"normalization ({normalized_key!r}); ambiguity is rejected"
                )
            normalized[normalized_key] = normalize_value(
                item, f"{path}.{normalized_key}"
            )
        return normalized
    if isinstance(value, Sequence) and not isinstance(
        value, (bytes, bytearray)
    ):
        return [
            normalize_value(item, f"{path}[{index}]")
            for index, item in enumerate(value)
        ]
    raise CanonicalizationError(
        f"{path} has unsupported canonical type {type(value).__name__}"
    )


def canonical_json_body(value: Any) -> str:
    """Compact deterministic JSON for a normalized value.

    Contract defaults must already be materialized by the caller (for example by
    hashing a validated model rather than ``model_dump(exclude_unset=True)``).
    """
    normalized = normalize_value(value)
    try:
        return json.dumps(
            normalized,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
        raise CanonicalizationError(
            f"value cannot be encoded as canonical JSON: {exc}"
        ) from exc


def canonical_sha256(
    value: Any,
    *,
    record_type: str,
    contract_version: int,
) -> str:
    """SHA-256 over the canonical body with explicit hash domain separation."""
    if not _is_record_type(record_type):
        raise CanonicalizationError(
            f"record_type must be a bounded lowercase token, got {record_type!r}"
        )
    if not _is_bounded_int(contract_version) or contract_version < 1:
        raise CanonicalizationError(
            "contract_version must be a positive integer for domain separation"
        )
    body = canonical_json_body(value)
    domain = (
        f"{CANONICAL_JSON_VERSION}\n{record_type}\n{contract_version}\n"
    )
    return hashlib.sha256((domain + body).encode("utf-8")).hexdigest()


def canonical_contract_sha256(
    model: BaseModel,
    *,
    record_type: str,
    exclude: tuple[str, ...] = (),
) -> str:
    """Canonical hash of a validated contract, excluding declared hash fields.

    ``model_dump`` is intentionally called without ``exclude_unset`` or
    ``exclude_defaults``: every contract default is materialized, and explicit
    ``None`` values remain present.
    """
    body = model.model_dump(mode="python", exclude=set(exclude))
    return canonical_sha256(
        body,
        record_type=record_type,
        contract_version=model.contract_version,
    )


__all__ = [
    "CANONICAL_JSON_VERSION",
    "CANONICAL_JSON_VERSION_NUMBER",
    "CanonicalizationError",
    "canonical_contract_sha256",
    "canonical_json_body",
    "canonical_sha256",
    "format_canonical_timestamp",
    "normalize_value",
]
