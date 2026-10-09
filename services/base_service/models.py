from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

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
    durationSec: Optional[StrictInt] = Field(
        default=None, ge=CHAOS_DURATION_SEC_MIN, le=CHAOS_DURATION_SEC_MAX
    )
    latencyMs: Optional[StrictInt] = Field(
        default=None, ge=CHAOS_LATENCY_MS_MIN, le=CHAOS_LATENCY_MS_MAX
    )

    @field_validator("time", mode="before")
    @classmethod
    def _validate_time_is_rfc3339_with_timezone(cls, value: object) -> str:
        """Enforce that ``time`` is an RFC 3339 date-time string with timezone.

        The JSON Schema declares ``time`` as ``{"type": "string", "format": "date-time"}``.
        This validator rejects numeric Unix timestamps, numeric strings,
        timezone-naive values, and malformed strings that Pydantic's default
        datetime coercion would otherwise accept.
        """
        if not isinstance(value, str):
            raise ValueError(
                "time must be an RFC 3339 date-time string, not "
                f"{type(value).__name__}"
            )
        # Parse as ISO 8601 / RFC 3339. Accept the common "Z" suffix.
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(
                "time must be a valid RFC 3339 date-time string"
            ) from exc
        if parsed.tzinfo is None:
            raise ValueError(
                "time must include explicit timezone information (RFC 3339)"
            )
        return value
