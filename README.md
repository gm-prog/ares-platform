# ARES — Autonomous Resilience & Engineering System

ARES is a prototype for exercising service resilience and detecting anomalies in service metrics.

## Current capabilities

- A FastAPI anomaly service accepts metric vectors and returns autoencoder reconstruction results.
- A FastAPI payment target simulates latency and request failures through configurable in-memory fault settings.
- A base service exposes Prometheus metrics, structured logs, trace identifiers, and application-level chaos scenarios.
- A traffic script, a Streamlit dashboard, and service tests support local exploration.

The React dashboard source is under `ares-dashboard/`. It is currently a standalone UI shell and is not connected to the service APIs. The root Docker Compose stack runs the anomaly detector and payment target; the base service is not included in that stack.

## Architecture

The project uses Python and FastAPI for its services, PyTorch for the anomaly autoencoder, Prometheus client instrumentation for telemetry, and React for the dashboard shell. Dockerfiles are provided for the services, and Kubernetes manifests are under `k8s/`.

## Run locally with Docker

From the project root, build and start the Compose services:

```bash
docker compose up --build
```

The anomaly detector listens on port `8001`; the payment target listens on port `8002`. Both provide `/healthz`. Use `/api/v1/detect` on the anomaly service and `/api/v1/pay` on the payment target.

## Development status

This is a recovered prototype baseline, not a production-ready resilience platform. The anomaly autoencoder has no trained weights, so anomaly accuracy has not been established. Its rolling threshold baseline is in-memory process-local state and resets when the service restarts. Fault injection is application-level simulation, and the React shell is not integrated with the APIs. See the service tests and individual `requirements.txt` files when developing locally.
