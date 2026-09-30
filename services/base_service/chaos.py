import asyncio
import json
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse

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

    async def apply(self, payload: dict[str, Any]) -> dict[str, Any]:
        scenario = payload["scenario"]
        target_service = payload["targetService"]

        try:
            if scenario == "network_delay":
                await self.inject_latency(payload.get("latencyMs", 1000))
            elif scenario == "cpu_spike":
                await self.inject_cpu_spike(payload.get("durationSec", 1))
            elif scenario == "pod_failure":
                self.inject_pod_failure()
            elif scenario == "combined_chaos":
                await self.inject_latency(payload.get("latencyMs", 1000))
                await self.inject_cpu_spike(payload.get("durationSec", 1))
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


def register_chaos_handlers(app: FastAPI, injector: ChaosInjector) -> None:
    app.state.chaos_injector = injector

    @app.middleware("http")
    async def chaos_header_middleware(request: Request, call_next):
        chaos_header = request.headers.get("x-ares-chaos")
        if chaos_header:
            try:
                payload = json.loads(chaos_header)
            except json.JSONDecodeError:
                return JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={
                        "detail": "x-ares-chaos must contain a JSON chaos payload",
                    },
                )

            if payload.get("targetService") == "base_service":
                try:
                    await injector.apply(payload)
                except HTTPException as exc:
                    return JSONResponse(
                        status_code=exc.status_code,
                        content={"detail": exc.detail},
                    )

        return await call_next(request)
