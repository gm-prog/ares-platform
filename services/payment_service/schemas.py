from pydantic import BaseModel, Field
from typing import Optional

class PaymentRequest(BaseModel):
    account_id: str = Field(..., json_schema_extra={"example": "acc_12345"})
    amount_usd: float = Field(..., gt=0.0, json_schema_extra={"example": 49.99})
    currency: str = Field(default="USD", json_schema_extra={"example": "USD"})

class PaymentResponse(BaseModel):
    transaction_id: str
    status: str
    amount_usd: float
    latency_applied_ms: float

class FaultConfig(BaseModel):
    inject_latency_ms: float = Field(default=0.0, ge=0.0)
    error_rate_pct: float = Field(default=0.0, ge=0.0, le=100.0)
