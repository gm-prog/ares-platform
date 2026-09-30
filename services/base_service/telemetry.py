import logging
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from prometheus_client import Counter, Histogram
from pythonjsonlogger import jsonlogger


trace_id_context: ContextVar[str | None] = ContextVar(
    "trace_id_context", default=None
)
span_id_context: ContextVar[str | None] = ContextVar("span_id_context", default=None)
LOG_SCHEMA_FIELDS = {"timestamp", "service", "level", "msg", "trace_id", "span_id"}
LOG_FORMAT = (
    "%(asctime)s %(service)s %(levelname)s %(message)s %(trace_id)s %(span_id)s"
)

ARES_CHAOS_INJECTIONS_TOTAL = Counter(
    "ares_chaos_injections_total",
    "Total ARES chaos injections.",
    ["scenario", "target_service", "outcome"],
)

ARES_REQUEST_LATENCY_SECONDS = Histogram(
    "ares_request_latency_seconds",
    "ARES request latency in seconds.",
    ["method", "path", "status_code"],
)


class TraceContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.service = record.name
        record.trace_id = trace_id_context.get() or "-"
        record.span_id = span_id_context.get() or "-"
        return True


class AresJsonFormatter(jsonlogger.JsonFormatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()

    def process_log_record(self, log_record):
        log_record["timestamp"] = log_record.pop("asctime", None)
        log_record["level"] = log_record.pop("levelname", None)
        log_record["msg"] = log_record.pop("message", None)
        log_record = super().process_log_record(log_record)
        return {key: log_record[key] for key in LOG_SCHEMA_FIELDS if key in log_record}


def configure_json_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(TraceContextFilter())
    handler.setFormatter(AresJsonFormatter(LOG_FORMAT))

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO)


def record_chaos_injection(
    scenario: str, target_service: str, outcome: str = "success"
) -> None:
    ARES_CHAOS_INJECTIONS_TOTAL.labels(
        scenario=scenario,
        target_service=target_service,
        outcome=outcome,
    ).inc()


def register_telemetry(app: FastAPI) -> None:
    @app.middleware("http")
    async def telemetry_middleware(request: Request, call_next):
        trace_id = request.headers.get("x-trace-id") or uuid.uuid4().hex
        span_id = request.headers.get("x-span-id") or uuid.uuid4().hex[:16]
        trace_token = trace_id_context.set(trace_id)
        span_token = span_id_context.set(span_id)
        start = time.perf_counter()
        status_code = 500

        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["x-trace-id"] = trace_id
            response.headers["x-span-id"] = span_id
            return response
        finally:
            elapsed = time.perf_counter() - start
            ARES_REQUEST_LATENCY_SECONDS.labels(
                method=request.method,
                path=request.url.path,
                status_code=str(status_code),
            ).observe(elapsed)
            trace_id_context.reset(trace_token)
            span_id_context.reset(span_token)
