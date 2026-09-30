# ARES Platform

## Environment Setup

Run the setup script from the project root:

```bash
chmod +x scripts/setup_env.sh
./scripts/setup_env.sh
```

Activate the virtual environment:

```bash
source .venv/bin/activate
```

The setup script checks for Python 3.10 or newer, creates `.venv`, upgrades
`pip`, `setuptools`, and `wheel`, then installs the baseline development and
service dependencies.

## Standard Endpoints

ARES services should expose these endpoints:

- `/health`: Returns service health status for readiness and liveness checks.
- `/metrics`: Exposes Prometheus-compatible metrics.
