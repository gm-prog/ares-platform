# ARES Platform

## Environment Setup

Run the setup script from the project root on Linux x86_64 with CPython 3.15:

```bash
chmod +x scripts/setup_env.sh
./scripts/setup_env.sh
```

Activate the virtual environment:

```bash
source .venv/bin/activate
```

`scripts/setup_env.sh` is a Linux x86_64 (amd64) setup path. It requires
CPython 3.15 and installs the pinned CPU-only PyTorch wheel for the anomaly
service. That wheel is an AMD64 (`manylinux_*_x86_64`) build, so the anomaly
Docker image also requires an AMD64 wheel and targets `linux/amd64`.

ARM64 developer hosts require working x86_64 emulation (such as Docker
Desktop's built-in emulation or QEMU) to use this setup path and the anomaly
image. Without x86_64 emulation, use an x86_64 host.

The project-wide Python support floor is Python `>=3.13` (declared in
`pyproject.toml`). This is broader than the stricter `scripts/setup_env.sh`
requirement of Linux x86_64 with CPython 3.15. The setup script checks for
Python 3.13 or newer first, creates `.venv`, and then enforces Linux x86_64 and
CPython 3.15 before installing the pinned CPU PyTorch wheel. It upgrades `pip`,
`setuptools`, and `wheel`, then installs the baseline development and service
dependencies.

`scripts/ci/service_python_versions.json` is the CI expected-runtime
configuration. It records the expected Python version for each service image.
Service Dockerfiles retain their actual pinned base-image declarations. CI
builds each image from its Dockerfile, inspects the resulting Python runtime in
the built image, and checks that runtime against the expected versions in
`service_python_versions.json`; CI does not generate Dockerfiles from that
configuration file.

## Standard Endpoints

ARES services should expose these endpoints:

- `/health`: Returns service health status for readiness and liveness checks.
- `/metrics`: Exposes Prometheus-compatible metrics.
