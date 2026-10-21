import asyncio
import json
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from models import CHAOS_LOCAL_TARGET_SERVICE, ChaosPayload, SCENARIO_PARAMETERS
from telemetry import record_chaos_injection


class ChaosInjector:
    async def inject_latency(self, ms: int) -> None:
        await asyncio.sleep(ms / 1000)

    async def inject_cpu_spike(self, duration_sec: int) -> None:
        await asyncio.to_thread(self._spin_cpu, duration_sec)

    def inject_pod_failure(self) -> None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Simulated pod failure",
        )

    async def apply(self, payload: ChaosPayload) -> dict[str, Any]:
        """Inject the fault described by a validated chaos payload.

        The payload must be a ``ChaosPayload`` instance (validated on both
        ingress paths). The injector acts in the local base-service process;
        it does not dispatch faults to other services.
        """
        scenario = payload.scenario
        target_service = payload.targetService

        # Validate scenario/parameter combinations: reject parameters that the
        # selected scenario does not use, rather than silently ignoring them.
        accepted = SCENARIO_PARAMETERS.get(scenario, frozenset())
        supplied_extras: list[str] = []
        if "latencyMs" not in accepted and payload.latencyMs is not None:
            supplied_extras.append("latencyMs")
        if "durationSec" not in accepted and payload.durationSec is not None:
            supplied_extras.append("durationSec")
        if supplied_extras:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"scenario {scenario!r} does not accept: "
                    f"{', '.join(sorted(supplied_extras))}"
                ),
            )

        try:
            if scenario == "network_delay":
                await self.inject_latency(payload.latencyMs if payload.latencyMs is not None else 1000)
            elif scenario == "cpu_spike":
                await self.inject_cpu_spike(payload.durationSec if payload.durationSec is not None else 1)
            elif scenario == "pod_failure":
                self.inject_pod_failure()
            elif scenario == "combined_chaos":
                await self.inject_latency(payload.latencyMs if payload.latencyMs is not None else 1000)
                await self.inject_cpu_spike(payload.durationSec if payload.durationSec is not None else 1)
            elif scenario == "database_outage":
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Simulated database outage",
                )
        except HTTPException:
            record_chaos_injection(scenario, target_service, "error")
            raise

        record_chaos_injection(scenario, target_service)

        return {
            "status": "injected",
            "targetService": target_service,
            "scenario": scenario,
        }

    def _spin_cpu(self, duration_sec: int) -> None:
        deadline = time.monotonic() + duration_sec
        value = 0
        while time.monotonic() < deadline:
            value = (value * 31 + 7) % 1_000_003


def _validate_chaos_payload(data: Any) -> ChaosPayload:
    """Validate a chaos payload from either the header or the body.

    Raises ``HTTPException`` with status 400 on any validation failure.
    The returned payload is a fully validated ``ChaosPayload``.
    """
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="x-ares-chaos must contain a JSON object",
        )
    try:
        return ChaosPayload.model_validate(data)
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="x-ares-chaos failed schema validation",
        )


def register_chaos_handlers(app: FastAPI, injector: ChaosInjector) -> None:
    app.state.chaos_injector = injector

    @app.middleware("http")
    async def chaos_header_middleware(request: Request, call_next):
        chaos_header = request.headers.get("x-ares-chaos")
        if chaos_header:
            # The POST /api/v1/chaos/inject route uses the request body as its
            # sole input. Supplying x-ares-chaos on that route is ambiguous
            # (two ingress mechanisms for one endpoint) and is rejected before
            # any injection to prevent double-injection or side-effects before
            # body validation. The rstrip('/') guards against the trailing-slash
            # form, which middleware sees before Starlette's route normalization.
            if request.url.path.rstrip("/") == "/api/v1/chaos/inject":
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={
                        "detail": (
                            "x-ares-chaos header is not accepted on "
                            "/api/v1/chaos/inject; use the request body"
                        ),
                    },
                )

            try:
                data = json.loads(chaos_header)
            except (json.JSONDecodeError, ValueError):
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={
                        "detail": "x-ares-chaos must contain a JSON chaos payload",
                    },
                )

            # Validate the parsed data through the same schema used by the body
            # route, so header and body input are treated identically.
            try:
                payload = _validate_chaos_payload(data)
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code,
                    content=exc.detail if isinstance(exc.detail, dict) else {"detail": str(exc.detail)},
                )

            # The base service injects faults locally only. A header targeting
            # a different service is rejected rather than silently applying a
            # local fault under a remote name.
            if payload.targetService != CHAOS_LOCAL_TARGET_SERVICE:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={
                        "detail": (
                            f"base_service chaos endpoint only accepts "
                            f"targetService={CHAOS_LOCAL_TARGET_SERVICE!r}"
                        ),
                    },
                )

            try:
                await injector.apply(payload)
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code,
                    content={"detail": exc.detail},
                )

        return await call_next(request)
