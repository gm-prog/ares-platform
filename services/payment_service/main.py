import asyncio
import uuid
import random
from fastapi import FastAPI, HTTPException, status
from services.payment_service.schemas import PaymentRequest, PaymentResponse, FaultConfig

app = FastAPI(
    title="ARES Platform - Upstream Payment Target Service",
    version="0.1.0"
)

# In-memory fault injection configuration
fault_state = FaultConfig()

@app.get("/healthz", status_code=status.HTTP_200_OK)
def health_check():
    return {"status": "healthy", "service": "payment_service"}

@app.post("/api/v1/faults/configure", status_code=status.HTTP_200_OK)
def configure_faults(config: FaultConfig):
    global fault_state
    fault_state = config
    return {"message": "Fault state updated successfully", "current_config": fault_state}

@app.get("/api/v1/faults/config", response_model=FaultConfig)
def get_fault_config():
    return fault_state

@app.post("/api/v1/pay", response_model=PaymentResponse, status_code=status.HTTP_200_OK)
async def process_payment(request: PaymentRequest):
    # 1. Apply simulated latency fault
    if fault_state.inject_latency_ms > 0:
        await asyncio.sleep(fault_state.inject_latency_ms / 1000.0)

    # 2. Apply simulated error rate fault
    if fault_state.error_rate_pct > 0:
        if random.uniform(0, 100) < fault_state.error_rate_pct:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Payment processing failed due to injected system fault."
            )

    return PaymentResponse(
        transaction_id=f"tx_{uuid.uuid4().hex[:10]}",
        status="SUCCESS",
        amount_usd=request.amount_usd,
        latency_applied_ms=fault_state.inject_latency_ms
    )
