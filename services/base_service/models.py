from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt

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

    time: datetime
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
