from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class ChaosPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time: datetime
    targetService: str = Field(min_length=1)
    scenario: Literal[
        "pod_failure",
        "network_delay",
        "cpu_spike",
        "database_outage",
        "combined_chaos",
    ]
    durationSec: Optional[int] = Field(default=None, ge=1)
    packetLoss: Optional[float] = Field(default=None, ge=0, le=100)
    latencyMs: Optional[int] = Field(default=None, ge=0)
