import logging

from fastapi import FastAPI, HTTPException, status
from prometheus_fastapi_instrumentator import Instrumentator

from chaos import ChaosInjector, register_chaos_handlers
from models import CHAOS_LOCAL_TARGET_SERVICE, ChaosPayload
from telemetry import configure_json_logging, register_telemetry


configure_json_logging()
logger = logging.getLogger("ares.base_service")

chaos_injector = ChaosInjector()
app = FastAPI(title="ARES Base Service")
Instrumentator().instrument(app).expose(app, endpoint="/metrics")
register_chaos_handlers(app, chaos_injector)
register_telemetry(app)


@app.get("/health")
async def health():
    return {"status": "healthy", "service": "base_service"}


@app.get("/api/v1/resource")
async def get_resource():
    logger.info("Processing resource request")
    return {"data": "ARES Telemetry Active"}


@app.post("/api/v1/chaos/inject")
async def inject_chaos(payload: ChaosPayload):
    # The base service chaos endpoint injects faults into the local base-service
    # process only. Rejecting a remote target name prevents the response from
    # misrepresenting a local fault as though a different service was targeted.
    if payload.targetService != CHAOS_LOCAL_TARGET_SERVICE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"base_service chaos endpoint only accepts "
                f"targetService={CHAOS_LOCAL_TARGET_SERVICE!r}"
            ),
        )
    logger.info(
        "Chaos scenario triggered",
        extra={
            "chaos_scenario": payload.scenario,
            "target_service": payload.targetService,
        },
    )
    return await chaos_injector.apply(payload)
