"""Golden and negative tests for ARES-CANONICAL-JSON-V1.

The golden vectors below were computed independently of the implementation
(plain ``json.dumps`` with sorted keys and compact separators over NFC-normalized
values, then SHA-256 over the documented domain-separation prefix). They must
change only through a new canonicalization version.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from services.incident_service.execution_canonical import (
    CANONICAL_JSON_VERSION,
    CanonicalizationError,
    canonical_contract_sha256,
    canonical_json_body,
    canonical_sha256,
    format_canonical_timestamp,
    normalize_value,
)
from services.incident_service.execution_contracts import ExecutionError

# Golden vector 1: nested objects, array order, explicit null, boolean, integer,
# and a decomposed combining sequence that NFC-normalizes to U+00E9.
GOLDEN_OBJECT = {
    "z": ["b", "a", 3],
    "a": {"nested": None, "flag": True},
    "unicode": "e\u0301",
    "count": 42,
}
GOLDEN_OBJECT_BODY = (
    '{"a":{"flag":true,"nested":null},"count":42,'
    '"unicode":"\u00e9","z":["b","a",3]}'
)
GOLDEN_OBJECT_HASH = (
    "fad1e45bb0e20c39c244f255708c659039456a58d6f77165fc864d4289d26ff2"
)

# Golden vector 2: a +05:30 timestamp normalized to fixed-width UTC.
GOLDEN_TIMESTAMP_INPUT = {
    "observed_at": datetime(
        2026, 12, 10, 15, 30, 5, 123456,
        tzinfo=timezone(timedelta(hours=5, minutes=30)),
    ),
    "note": "ok",
}
GOLDEN_TIMESTAMP_BODY = (
    '{"note":"ok","observed_at":"2026-12-10T10:00:05.123456Z"}'
)
GOLDEN_TIMESTAMP_HASH = (
    "4e681d7557e8bcd2283c252d339c3ed671d8d10955313c13aacfd1cec5e386e4"
)

# Golden vector 3: the same body hashes differently under another domain.
GOLDEN_NULL_BODY = '{"a":null}'
GOLDEN_NULL_AUDIT_HASH = (
    "6c2ac6e4ad2461f3dbfb8ec289996d0f8815197f974401c5f163b710e86dcb48"
)
GOLDEN_OBJECT_OTHER_DOMAIN_HASH = (
    "f6c554d9a44c821660e2a8e59c817e888bebbcbb8f948e2d6349acabfed61914"
)
GOLDEN_OBJECT_VERSION_TWO_HASH = (
    "83c53120bc5dc65963f4cf00f0ecaa2e31937bd4486f69186d21977ccf9ca6f6"
)


def test_canonicalization_version_is_explicit() -> None:
    assert CANONICAL_JSON_VERSION == "ARES-CANONICAL-JSON-V1"


def test_golden_object_body_and_hash() -> None:
    assert canonical_json_body(GOLDEN_OBJECT) == GOLDEN_OBJECT_BODY
    assert (
        canonical_sha256(
            GOLDEN_OBJECT,
            record_type="operation-parameters",
            contract_version=1,
        )
        == GOLDEN_OBJECT_HASH
    )


def test_golden_timestamp_normalization() -> None:
    assert canonical_json_body(GOLDEN_TIMESTAMP_INPUT) == GOLDEN_TIMESTAMP_BODY
    assert (
        canonical_sha256(
            GOLDEN_TIMESTAMP_INPUT,
            record_type="execution-verification",
            contract_version=1,
        )
        == GOLDEN_TIMESTAMP_HASH
    )
    utc_equivalent = {
        "observed_at": datetime(
            2026, 12, 10, 10, 0, 5, 123456, tzinfo=timezone.utc
        ),
        "note": "ok",
    }
    assert canonical_json_body(utc_equivalent) == GOLDEN_TIMESTAMP_BODY


def test_explicit_null_is_distinct_from_an_omitted_field() -> None:
    assert canonical_json_body({"a": None}) == GOLDEN_NULL_BODY
    assert canonical_json_body({"a": None}) != canonical_json_body({})


def test_golden_hashes_are_domain_separated() -> None:
    # Same body, different record type -> different digest.
    assert (
        canonical_sha256(
            GOLDEN_OBJECT, record_type="audit-event", contract_version=1
        )
        == GOLDEN_OBJECT_OTHER_DOMAIN_HASH
    )
    assert GOLDEN_OBJECT_OTHER_DOMAIN_HASH != GOLDEN_OBJECT_HASH
    # Same body and record type, different contract version -> different digest.
    assert (
        canonical_sha256(
            GOLDEN_OBJECT,
            record_type="operation-parameters",
            contract_version=2,
        )
        == GOLDEN_OBJECT_VERSION_TWO_HASH
    )
    assert (
        canonical_sha256({"a": None}, record_type="audit-event", contract_version=1)
        == GOLDEN_NULL_AUDIT_HASH
    )


def test_unicode_nfc_normalization_is_applied_to_values_and_keys() -> None:
    decomposed = normalize_value({"e\u0301": "e\u0301"})
    assert decomposed == {"\u00e9": "\u00e9"}
    assert canonical_json_body({"e\u0301": "e\u0301"}) == canonical_json_body(
        {"\u00e9": "\u00e9"}
    )


def test_normalized_key_collision_is_rejected() -> None:
    with pytest.raises(CanonicalizationError):
        canonical_json_body({"e\u0301": 1, "\u00e9": 2})


def test_array_order_is_preserved() -> None:
    assert canonical_json_body([3, 1, 2]) == "[3,1,2]"
    assert canonical_json_body([3, 1, 2]) != canonical_json_body([1, 2, 3])


def test_tuples_encode_like_lists() -> None:
    assert canonical_json_body(("a", 1)) == canonical_json_body(["a", 1])


def test_binary_floats_nan_and_infinity_are_rejected() -> None:
    for value in (1.0, 0.1, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(CanonicalizationError):
            canonical_json_body({"value": value})
    with pytest.raises(CanonicalizationError):
        canonical_json_body([{"nested": [1.25]}])


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(CanonicalizationError):
        canonical_json_body({"observed_at": datetime(2026, 12, 10, 10, 0)})
    with pytest.raises(CanonicalizationError):
        format_canonical_timestamp(datetime(2026, 12, 10, 10, 0))


def test_timestamp_rendering_is_fixed_width_and_ends_with_z() -> None:
    rendered = format_canonical_timestamp(
        datetime(2026, 1, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
    )
    assert rendered == "2026-01-02T03:04:05.000006Z"
    assert len(rendered) == len("2026-01-02T03:04:05.000006Z")
    assert rendered.endswith("Z")


def test_unsupported_values_are_rejected() -> None:
    for value in ({1, 2}, b"bytes", object()):
        with pytest.raises(CanonicalizationError):
            canonical_json_body({"value": value})
    with pytest.raises(CanonicalizationError):
        canonical_json_body({1: "non-string key"})


def test_invalid_record_types_and_versions_are_rejected() -> None:
    for record_type in ("", "UPPER", "with space", "x" * 65, "1-leading"):
        with pytest.raises(CanonicalizationError):
            canonical_sha256({}, record_type=record_type, contract_version=1)
    for version in (0, -1, True, "1"):
        with pytest.raises(CanonicalizationError):
            canonical_sha256({}, record_type="audit-event", contract_version=version)


def test_compact_encoding_has_no_insignificant_whitespace() -> None:
    body = canonical_json_body({"b": [1, 2], "a": {"c": True}})
    assert body == '{"a":{"c":true},"b":[1,2]}'
    assert " " not in body
    assert "\n" not in body


def test_contract_hash_materializes_defaults_and_excludes_hash_fields() -> None:
    error = ExecutionError(code="PREFLIGHT_CONFLICT")
    body = error.model_dump(mode="python")
    assert body["contract_version"] == 1
    assert body["retryable"] is False
    assert body["occurred_at"] is None
    digest = canonical_contract_sha256(error, record_type="execution-error")
    assert digest == canonical_sha256(
        body, record_type="execution-error", contract_version=1
    )
    assert canonical_contract_sha256(
        error, record_type="execution-error"
    ) == digest
