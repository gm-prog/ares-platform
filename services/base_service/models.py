import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    GetJsonSchemaHandler,
    field_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema

#: Chaos parameter bounds. These are finite, documented, and local-prototype
#: safe: they prevent accidental or malicious long sleeps and CPU spins.
CHAOS_LATENCY_MS_MIN = 0
CHAOS_LATENCY_MS_MAX = 10_000
CHAOS_DURATION_SEC_MIN = 1
CHAOS_DURATION_SEC_MAX = 5
CHAOS_TARGET_SERVICE_MAX_LENGTH = 100

#: The base-service chaos endpoint injects faults into the local base-service
#: process only. It does not remotely dispatch faults to other services.
#: ``targetService`` must name the local target so the response cannot
#: misrepresent a local fault as a remote one.
CHAOS_LOCAL_TARGET_SERVICE = "base_service"

#: Supported scenarios and which optional parameters each one accepts.
#: Parameters that do not apply to a scenario must not be supplied; the
#: endpoint rejects the combination rather than silently ignoring them.
SCENARIO_PARAMETERS: dict[str, frozenset[str]] = {
    "network_delay": frozenset({"latencyMs"}),
    "cpu_spike": frozenset({"durationSec"}),
    "pod_failure": frozenset(),
    "database_outage": frozenset(),
    "combined_chaos": frozenset({"latencyMs", "durationSec"}),
}

#: RFC 3339 date-time grammar (section 5.6).
#:
#:   full-date   = YYYY-MM-DD
#:   separator   = T (uppercase)
#:   full-time   = HH:MM:SS [.fractional] (Z | +HH:MM | -HH:MM)
#:
#: This regex is intentionally strict:
#: - Uses ``re.ASCII`` so ``\d`` matches only ASCII digits 0-9 (RFC 3339
#:   requires ASCII digits; Python's default ``\d`` matches Unicode digits).
#: - Enforces RFC 3339 offset bounds: hour 00-23, minute 00-59.
#:   Python's ``datetime.fromisoformat`` normalizes out-of-range offsets
#:   (e.g., ``+05:60`` → ``+06:00``) rather than rejecting them, which
#:   would silently accept malformed input.
#: - Rejects space-separated date-times, ISO week-dates, ordinal dates,
#:   and any other syntax that ``fromisoformat`` would accept but that
#:   falls outside the RFC 3339 grammar declared by the JSON Schema contract.
_RFC3339_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}"                       # full-date: YYYY-MM-DD
    r"T"                                          # date-time separator (uppercase T)
    r"\d{2}:\d{2}:\d{2}"                         # partial-time: HH:MM:SS
    r"(?:\.\d+)?"                                # optional time-secfrac
    r"(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)"      # time-offset: Z or ±HH:MM (bounded)
    r"$",
    re.ASCII,
)


class _OptionalStrictInt:
    """Strict-integer field that is optional-by-omission but non-null when supplied.

    When the caller omits the field, the value is ``None`` (default). When the
    caller explicitly supplies ``null``, it is rejected. When an integer is
    supplied, it is validated strictly (no float/bool coercion).

    The generated JSON Schema describes ``{"type": "integer"}`` — matching the
    standalone ``chaos_scenario_schema.json`` contract — not ``anyOf: [integer,
    null]``. This prevents API documentation from advertising explicit null as
    valid when the runtime rejects it.
    """

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source_type: Any, handler: Any
    ) -> CoreSchema:
        return core_schema.no_info_before_validator_function(
            cls._reject_null,
            core_schema.with_default_schema(
                core_schema.int_schema(strict=True),
                default=None,
            ),
        )

    @classmethod
    def _reject_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError(
                "must be an integer when supplied; omit the field to use the default"
            )
        return v

    @classmethod
    def __get_pydantic_json_schema__(
        cls, schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        # Return only the integer type; bounds are added via json_schema_extra
        # in the Field definition to ensure standard JSON Schema keywords.
        return {"type": "integer"}


def _convert_bounds_to_standard_json_schema(schema: dict) -> None:
    """Convert Pydantic's internal ``ge``/``le`` to standard JSON Schema ``minimum``/``maximum``.

    Pydantic's ``Field(ge=..., le=...)`` generates non-standard ``ge``/``le`` keys
    in the JSON Schema. Standard JSON Schema uses ``minimum``/``maximum`` instead.
    This function modifies the schema in-place to use the standard keywords,
    ensuring the generated schema matches the standalone ``chaos_scenario_schema.json``
    contract and is interpretable by standard JSON Schema validators.

    Additionally removes ``default: null`` from the schema because the runtime
    rejects explicit null (only omission is allowed). Advertising ``null`` as
    the default would mislead API clients into sending null, which fails validation.
    The fields remain optional (not in the ``required`` list) so omission works.
    """
    if "ge" in schema:
        schema["minimum"] = schema.pop("ge")
    if "le" in schema:
        schema["maximum"] = schema.pop("le")
    # Remove default: null to prevent schema consumers from sending null
    if "default" in schema and schema["default"] is None:
        schema.pop("default")


class ChaosPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time: str
    targetService: str = Field(
        min_length=1, max_length=CHAOS_TARGET_SERVICE_MAX_LENGTH
    )
    scenario: Literal[
        "pod_failure",
        "network_delay",
        "cpu_spike",
        "database_outage",
        "combined_chaos",
    ]
    durationSec: Annotated[_OptionalStrictInt, Field(
        ge=CHAOS_DURATION_SEC_MIN,
        le=CHAOS_DURATION_SEC_MAX,
        json_schema_extra=_convert_bounds_to_standard_json_schema,
    )] = None
    latencyMs: Annotated[_OptionalStrictInt, Field(
        ge=CHAOS_LATENCY_MS_MIN,
        le=CHAOS_LATENCY_MS_MAX,
        json_schema_extra=_convert_bounds_to_standard_json_schema,
    )] = None

    @field_validator("time", mode="before")
    @classmethod
    def _validate_time_is_rfc3339_with_timezone(cls, value: object) -> str:
        """Enforce strict RFC 3339 date-time syntax with timezone.

        The JSON Schema declares ``time`` as
        ``{"type": "string", "format": "date-time"}`` (RFC 3339).
        This validator performs a two-stage check:

        1. **Lexical**: a regex matching the RFC 3339 grammar rejects
           numeric timestamps, numeric strings, space separators,
           ISO week-dates, ordinal dates, Unicode digits, and malformed
           strings. The regex enforces RFC 3339 offset bounds (hour
           00-23, minute 00-59) to prevent ``fromisoformat`` from
           silently normalizing out-of-range offsets.

        2. **Semantic**: ``datetime.fromisoformat`` verifies that the
           calendar date and clock values are actually valid (e.g.,
           rejects ``2026-02-30T00:00:00Z`` or ``2026-10-04T25:00:00Z``).

        Leap-second support (second value 60): RFC 3339 permits leap
        seconds under specific conditions, but Python's ``datetime``
        does not accept second 60. This implementation intentionally
        accepts a restricted subset of RFC 3339 that excludes leap
        seconds. The ``time`` field is request metadata and does not
        schedule injection, so leap-second precision is not required
        for the application's use case.
        """
        if not isinstance(value, str):
            raise ValueError(
                "time must be an RFC 3339 date-time string, not "
                f"{type(value).__name__}"
            )
        if not _RFC3339_DATETIME_RE.match(value):
            raise ValueError(
                "time must be a valid RFC 3339 date-time string "
                "(YYYY-MM-DDTHH:MM:SS[Z|±HH:MM])"
            )
        # Semantic validation: ensure the date/time values are real.
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(
                "time contains invalid date or time values"
            ) from exc
        return value
