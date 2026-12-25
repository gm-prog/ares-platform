# Phase 0.28.2 Phase 0b Runtime Evidence

**Status: PENDING CI EVIDENCE.** This artifact records Phase 0b runtime-support
alignment under the implementation authorization in
`review-artifacts/phase-0.28.2-implementation-authorization-proposal.md`
(Section 2.1 item 1, Section 5 Phase 0b, Section 6 item 6). It covers Phase 0b
only. It does not start Phase 1 and does not record any production deployment,
migration, DDL, identity, or production-state change.

Implementation-evidence fields that have not yet been observed in CI are marked
`PENDING`. They must be replaced from the cited CI run output before this
artifact is treated as Phase 0b exit-gate evidence. A `PENDING` field is not a
`PASS`.

## Authorization and evidence source

- Implementation authorization: merged PR #21 on `main` at
  `9641be7d138328620dce8a3a65e3afd22b709d13`; the authorization record is
  `review-artifacts/phase-0.28.2-implementation-authorization-proposal.md`.
- Implementation branch base: `9641be7d138328620dce8a3a65e3afd22b709d13`
  (`origin/main` at implementation start; branch
  `feat/phase-0b-runtime-alignment`).
- CI run URL and head SHA: **PENDING**
- CI job `build-containers` result: **PENDING**
- CI runtime evidence artifact: `phase-0b-runtime-evidence` (**PENDING** run)
- CI script: `scripts/ci/verify_service_images.sh`
- CI workflow: `.github/workflows/ci.yml`

The CI script builds all four service images with `--pull --platform
linux/amd64`, records each built image's exact image ID (`{{.Id}}`), checks the
built platform, verifies the actual Python interpreter, `pip check`, production
image isolation, and service-specific critical dependencies/behavior inside
that exact image, and runs the service tests inside a temporary container layer
derived from the exact production image digest. Test-only Python packages are
installed into that ephemeral container layer from the service's
`requirements-test.txt`; they are not part of the production image. Every CI
evidence line is keyed by the service name and the exact built image digest.

Docker image IDs are content-addressable configuration digests that include
build metadata such as the image creation timestamp. A later rebuild of the
same source can therefore have a different image ID; every CI run binds its own
runtime/test results to the exact image ID it built and tested.

## Owner-approved on-demand image re-pin policy

Recorded in `review-artifacts/phase-0.28.2-implementation-authorization-proposal.md`
Section 3, Owner Choice 6 ("Owner-directed image re-pin policy - recorded
2026-12-25"):

- Policy: on-demand, owner-directed engineering policy; not a recurring
  maintenance contract.
- No fixed calendar schedule: no fixed monthly, quarterly, or other
  calendar-based re-pin schedule applies.
- Owner-requested reviews: the owner may request an image review or re-pin at
  any time and as frequently as desired.
- Review triggers: relevant Python patch/security releases; official
  base-image security rebuilds; applicable OS CVEs; runtime support/EOL
  changes; dependency security issues affecting an image; and owner
  instructions.
- Per-image evaluation: each of `incident_service`, `anomaly_service`,
  `payment_service`, and `base_service` is evaluated independently.
- Decision and record: re-pin when required by a trigger or owner decision; if
  a triggered review does not result in re-pinning, record the reason and risk
  decision. Record the review date, trigger, old and new base-image digest,
  resulting service-image digest, runtime, and verification evidence.
- No automatic production change is made under this policy.
- Approver: `gm-prog`
- Owner approval date: `2026-12-25`
- Effective date: `2026-12-25`

Initial-compliance status: all four service images use base references pinned
by multi-arch manifest digest, and the policy and approval are recorded. As of
`2026-12-25`, no re-pin event is yet due under the on-demand policy; initial
images use the current official manifests verified for this evidence record.
Ongoing compliance requires each subsequent triggered/due re-pin (or an
explicit "no event yet due" entry) to be recorded in this artifact.

## Runtime selection evaluation (pre-CI discovery probes)

These are real pre-implementation compatibility probes run in read-only
candidate containers against this worktree; they inform the runtime choice but
do not substitute for the CI in-image results bound to built service-image
digests below.

- Verified official multi-arch manifests on 2026-12-25 with
  `docker buildx imagetools inspect`:
  - `python:3.15.3-slim-trixie` index digest
    `sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a`
    (interpreter 3.15.3, slim-trixie, amd64 manifest
    `sha256:82b100fe5a2c095d1a0fa420414f8a0aff2703543f886fa20938c1b75aceeb20`).
  - `python:3.14.11-slim-trixie` index digest
    `sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0`
    (interpreter 3.14.11, slim-trixie, amd64 manifest
    `sha256:8548aabd3961a19911cca28aabb3791b9301a018a99af27e5105b49db1b15b12`).
  - `python:3.13.18-slim-trixie` index digest
    `sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f`
    (project support-floor probe; not used as a service base).
- Incident service on Python 3.15.3: `pip check` clean; service suite
  `1110 passed`.
- Payment service on Python 3.15.3: `pip check` clean; service suite
  `3 passed`.
- Anomaly service on Python 3.15.3 with explicit CPU PyTorch wheel
  `torch==2.16.0+cpu` from the official PyTorch CPU index: `pip check` clean;
  `torch.__version__ == "2.16.0+cpu"`; `torch.version.cuda is None`;
  `torch.cuda.is_available() is False`; no CUDA/NVIDIA/triton distributions;
  tensor matmul succeeds; service suite `127 passed`. The same CPU wheel and
  suite also passed on Python 3.14.11.
- Base service on Python 3.15.3, 3.14.11, and 3.13.18: `pip check` clean and
  `94 passed` on each, with identical resolved production versions. Selected
  runtime is Python 3.14.11 because direct dependencies
  `prometheus-client 0.27.0`, `prometheus-fastapi-instrumentator 8.1.1`,
  `python-json-logger 4.2.0`, and `httpx 0.29.0` declare classifiers through
  Python 3.14 only, while FastAPI/Uvicorn/Pydantic/NumPy/PyTorch declare
  Python 3.15 support. Selecting 3.14.11 for Base is the evidence-based
  conservative choice; Incident, Anomaly, and Payment are supported on 3.15.3.
- PyTorch CPU index supplied `torch==2.16.0+cpu` wheels for CPython 3.13, 3.14,
  and 3.15; the explicit local-version pin prevents pip from resolving the
  default CUDA build and avoids CUDA/NVIDIA/triton runtime dependencies.

## Project-wide configuration changes

- `pyproject.toml`: `requires-python = ">=3.13"`; Ruff `target-version =
  "py313"`; Black `target-version = ["py313"]`.
- CI: `lint-and-test` runs on Python 3.13 and verifies the support-floor
  configuration; the full test suite runs in that job. `hook-governance-windows`
  runs on Python 3.13. `build-containers` builds all four service images and
  runs in-image verification/tests.
- `scripts/setup_env.sh` and `docs/README.md` aligned to the 3.13 support floor
  and the CPU-only anomaly dependency path.
- Test-only dependencies are isolated in per-service `requirements-test.txt`
  files and installed only in ephemeral CI test layers (and the local
  development setup script).
- `.dockerignore` excludes `review-artifacts/` so runtime evidence updates do
  not enter root-context service images.

## Service image records

### 1. `incident_service`

- Built service image reference: `ares/incident-manager:ci`
- Built service image digest (exact image ID tested by CI): **PENDING**
- Built platform verification: **PENDING**
- Base image reference and digest:
  `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a`
  (multi-arch manifest-list index digest; the tag includes patch version
  3.15.3).
- Dockerfile: `services/incident_service/Dockerfile`
- Selected Python runtime: Python 3.15.3 (CPython).
- Selection rationale: Incident production dependencies (FastAPI, Uvicorn,
  Pydantic) resolve cleanly on Python 3.15.3; pre-CI probe shows `pip check`
  clean and all 1110 service tests pass. No direct dependency restricts this
  service below 3.15; 3.15.3 is the current supported official patch.
- Verified actual Python runtime inside built image (bound to built digest):
  **PENDING** (CI must record interpreter version, implementation, full version,
  executable, and platform under `stage=runtime` for the built image digest).
- Resolved critical production dependencies (bound to built digest):
  **PENDING** (CI `stage=critical_checks`: FastAPI, Uvicorn, Pydantic versions).
- Production `pip check`: **PENDING** (CI `stage=pip_check`).
- Production isolation check (test-only tooling absent): **PENDING** (CI
  `stage=production_isolation`; expected absent: `pytest`, `httpx`).
- In-image compatibility/smoke tests and results (bound to built digest):
  **PENDING**. Command:
  `python -m pytest services/incident_service -q` inside the built image after
  installing test-only dependencies into an ephemeral container layer from
  `services/incident_service/requirements-test.txt`; `pip check` also runs in
  that layer.
- Incident-specific SQLite diagnostics (Section 6 item 2, Choice 2; bound to
  built digest): **PENDING** CI values for Python version,
  `sqlite3.sqlite_version`, `sqlite3.sqlite_version_info`, PRAGMA probes
  (`foreign_keys`, `json_valid`, `user_version`), and route count. Pre-CI
  discovery on Python 3.15.3 observed Python 3.15.3, SQLite 3.46.1
  (`[3, 46, 1]`), `PRAGMA foreign_keys == 0`, `json_valid('{}') == 1`,
  `PRAGMA user_version == 0`. This diagnostic does not establish an ARES
  project-wide SQLite minimum; Choice 2 remains deferred/UNAPPROVED and no
  claim of execution on an older SQLite runtime is made.
- Re-pin policy and approval: owner-approved on-demand, per-image policy
  recorded in Section 3 Choice 6; effective `2026-12-25`; approver `gm-prog`,
  decision date `2026-12-25`. No re-pin event is yet due as of `2026-12-25`;
  initial base pin date `2026-12-25`.
- Evidence references: **PENDING** CI run URL/job and runtime-evidence artifact
  for this built digest; Dockerfile
  `services/incident_service/Dockerfile`; requirements
  `services/incident_service/requirements.txt` and
  `services/incident_service/requirements-test.txt`; CI script
  `scripts/ci/verify_service_images.sh`.

### 2. `anomaly_service`

- Built service image reference: `ares/anomaly-detector:ci`
- Built service image digest (exact image ID tested by CI): **PENDING**
- Built platform verification: **PENDING**
- Base image reference and digest:
  `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a`
  (multi-arch manifest-list index digest; tag includes patch version 3.15.3).
- Dockerfile: `services/anomaly_service/Dockerfile`
- Selected Python runtime: Python 3.15.3 (CPython).
- Selection rationale: CPU PyTorch wheel `torch==2.16.0+cpu` is available for
  CPython 3.15 and resolves without CUDA/NVIDIA/triton dependencies; FastAPI,
  Uvicorn, Pydantic, and NumPy support Python 3.15; pre-CI probe shows
  `127 passed` and clean `pip check`.
- Dependency manifest changes: removed ambiguous `torch --index-url
  https://download.pytorch.org/whl/cpu` from
  `services/anomaly_service/requirements.txt`; added explicit
  `services/anomaly_service/requirements-torch-cpu.txt` containing
  `--extra-index-url https://download.pytorch.org/whl/cpu` and
  `torch==2.16.0+cpu`. No unrelated dependency upgrade was made.
- Verified actual Python runtime inside built image (bound to built digest):
  **PENDING** (CI `stage=runtime` for the built image digest).
- Resolved critical production dependencies (bound to built digest):
  **PENDING** (CI `stage=critical_checks`: FastAPI, Uvicorn, Pydantic, NumPy,
  Torch versions).
- CPU PyTorch verification inside built image (bound to built digest):
  **PENDING** CI values for `torch.__version__`, installed `torch`
  distribution version, `torch.version.cuda is None`, torch CUDA availability,
  CUDA/NVIDIA/triton distribution absence, and model forward output shape.
  Pre-CI discovery on Python 3.15.3 observed `2.16.0+cpu`,
  `torch.version.cuda is None`, `torch.cuda.is_available() is False`, no
  CUDA/NVIDIA/triton distributions, and successful model forward matmul.
- Production `pip check`: **PENDING** (CI `stage=pip_check`).
- Production isolation check (test-only tooling absent): **PENDING** (CI
  `stage=production_isolation`; expected absent: `pytest`, `httpx`, `requests`;
  `requests` is test-only for `scripts.payment_telemetry` imports and is not a
  production anomaly requirement).
- In-image compatibility/smoke tests and results (bound to built digest):
  **PENDING**. Command:
  `python -m pytest services/anomaly_service -q` inside the built image after
  installing test-only dependencies into an ephemeral container layer from
  `services/anomaly_service/requirements-test.txt`; `pip check` also runs in
  that layer.
- Re-pin policy and approval: owner-approved on-demand, per-image policy
  recorded in Section 3 Choice 6; effective `2026-12-25`; approver `gm-prog`,
  decision date `2026-12-25`. No re-pin event is yet due as of `2026-12-25`;
  initial base pin date `2026-12-25`.
- Evidence references: **PENDING** CI run URL/job and runtime-evidence artifact
  for this built digest; Dockerfile `services/anomaly_service/Dockerfile`;
  requirements `services/anomaly_service/requirements.txt`,
  `services/anomaly_service/requirements-torch-cpu.txt`, and
  `services/anomaly_service/requirements-test.txt`; CI script
  `scripts/ci/verify_service_images.sh`.

### 3. `payment_service`

- Built service image reference: `ares/payment-target:ci`
- Built service image digest (exact image ID tested by CI): **PENDING**
- Built platform verification: **PENDING**
- Base image reference and digest:
  `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a`
  (multi-arch manifest-list index digest; tag includes patch version 3.15.3).
- Dockerfile: `services/payment_service/Dockerfile`
- Selected Python runtime: Python 3.15.3 (CPython).
- Selection rationale: Payment production dependencies (FastAPI, Uvicorn,
  Pydantic, Requests) resolve cleanly on Python 3.15.3; pre-CI probe shows
  `pip check` clean and all 3 service tests pass. No direct dependency
  restricts this service below 3.15; 3.15.3 is the current supported official
  patch.
- Verified actual Python runtime inside built image (bound to built digest):
  **PENDING** (CI `stage=runtime` for the built image digest).
- Resolved critical production dependencies (bound to built digest):
  **PENDING** (CI `stage=critical_checks`: FastAPI, Uvicorn, Pydantic, Requests
  versions).
- Production `pip check`: **PENDING** (CI `stage=pip_check`).
- Production isolation check (test-only tooling absent): **PENDING** (CI
  `stage=production_isolation`; expected absent: `pytest`).
- In-image compatibility/smoke tests and results (bound to built digest):
  **PENDING**. Command:
  `python -m pytest services/payment_service/test_payment.py -q` inside the
  built image after copying the test file and installing test-only dependencies
  into an ephemeral container layer from
  `services/payment_service/requirements-test.txt`; `pip check` also runs in
  that layer.
- Re-pin policy and approval: owner-approved on-demand, per-image policy
  recorded in Section 3 Choice 6; effective `2026-12-25`; approver `gm-prog`,
  decision date `2026-12-25`. No re-pin event is yet due as of `2026-12-25`;
  initial base pin date `2026-12-25`.
- Evidence references: **PENDING** CI run URL/job and runtime-evidence artifact
  for this built digest; Dockerfile `services/payment_service/Dockerfile`;
  requirements `services/payment_service/requirements.txt` and
  `services/payment_service/requirements-test.txt`; CI script
  `scripts/ci/verify_service_images.sh`.

### 4. `base_service`

- Built service image reference: `ares/base-service:ci`
- Built service image digest (exact image ID tested by CI): **PENDING**
- Built platform verification: **PENDING**
- Base image reference and digest:
  `python:3.14.11-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0`
  (multi-arch manifest-list index digest; tag includes patch version 3.14.11).
- Dockerfile: `services/base_service/Dockerfile`
- Selected Python runtime: Python 3.14.11 (CPython).
- Selection rationale: Base production suites pass identically on 3.13.18,
  3.14.11, and 3.15.3, but direct dependencies `prometheus-client 0.27.0`,
  `prometheus-fastapi-instrumentator 8.1.1`, `python-json-logger 4.2.0`, and
  `httpx 0.29.0` publish Python classifiers only through Python 3.14
  (no Python 3.15 classifier). 3.14.11 is therefore the conservative
  evidence-based supported runtime rather than blindly selecting newest.
- Verified actual Python runtime inside built image (bound to built digest):
  **PENDING** (CI `stage=runtime` for the built image digest).
- Resolved critical production dependencies (bound to built digest):
  **PENDING** (CI `stage=critical_checks`: FastAPI, Uvicorn, Pydantic,
  Prometheus client, Prometheus FastAPI instrumentator, python-json-logger,
  httpx versions).
- Production `pip check`: **PENDING** (CI `stage=pip_check`).
- Production isolation check (test-only tooling absent): **PENDING** (CI
  `stage=production_isolation`; expected absent: `pytest`).
- In-image compatibility/smoke tests and results (bound to built digest):
  **PENDING**. Command: `python -m pytest test_chaos.py -q` inside the built
  image after copying the test file and installing test-only dependencies into
  an ephemeral container layer from
  `services/base_service/requirements-test.txt`; `pip check` also runs in that
  layer.
- Re-pin policy and approval: owner-approved on-demand, per-image policy
  recorded in Section 3 Choice 6; effective `2026-12-25`; approver `gm-prog`,
  decision date `2026-12-25`. No re-pin event is yet due as of `2026-12-25`;
  initial base pin date `2026-12-25`.
- Evidence references: **PENDING** CI run URL/job and runtime-evidence artifact
  for this built digest; Dockerfile `services/base_service/Dockerfile`;
  requirements `services/base_service/requirements.txt` and
  `services/base_service/requirements-test.txt`; CI script
  `scripts/ci/verify_service_images.sh`.

## Phase 0b Section 6 item 6 acceptance field status

| Requirement field | Status |
| --- | --- |
| `pyproject.toml` support floor `requires-python >=3.13` | Configured; CI support-floor assertion **PENDING** |
| Ruff/Black targets aligned to 3.13 | Configured; Ruff run **PENDING** |
| CI executes on decided floor (Python 3.13) | Configured; CI job **PENDING** |
| No Python 3.10 in CI/container definitions (no EOL risk record) | Verified in repository diff |
| All four Dockerfiles updated to per-service digest-pinned Python runtime | Configured; CI base-reference and runtime verification **PENDING** |
| CI builds all four service images on `linux/amd64` | Configured; **PENDING** CI run |
| In-image compatibility/smoke tests for each exact built image digest | Script configured; **PENDING** CI results |
| Verified actual Python runtime inside each built image, bound to exact digest | Script configured; **PENDING** CI results |
| Built service-image reference/digest recorded separately from base reference/digest | Base refs recorded; built digests **PENDING** |
| Resolved critical dependency versions verified through builds/tests | Script configured; **PENDING** CI results |
| Anomaly CPU PyTorch verification inside built image | Script configured; **PENDING** CI results |
| Test-only dependencies kept out of production images | Manifest split configured; CI isolation check **PENDING** |
| Incident SQLite diagnostics bound to exact built digest | Script configured; **PENDING** CI results |
| Owner-approved on-demand per-image re-pin policy and approval recorded | Recorded; approver `gm-prog`, date `2026-12-25` |
| Initial-compliance image re-pin requirement (any re-pin due by exit gate completed) | No re-pin event yet due as of `2026-12-25`; initial pins verified |
| Full existing suite green at base plus new CI checks | Existing suite locally/probed green on candidate runtimes; fresh CI **PENDING** |

**Overall Phase 0b exit-gate status: PENDING** (not PASS until all CI-bound
fields are populated from actual CI evidence and the fresh CI run passes).
