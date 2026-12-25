# Phase 0.28.2 Phase 0b Runtime Evidence

**Status: RUN #155 IMPLEMENTATION EVIDENCE AND DOCUMENTATION CI #156 VERIFIED; SECTION 8 INDEPENDENT REVIEW PENDING**

CI run history:
- Original evidence-generating CI run: `51794934336` on implementation commit `6eac99fe0626759f353cd8e6e77bd142ff739ae5` (PASS)
- Successful verification CI run: `51795688589` on commit `e79777aed0913b68903c2b3b8692f66b692a76d8` (PASS)
- Failed verification CI run: `51802175347` on commit `8acca0e3fc7a5e1f33b6097592b9a5bbb78b95d1` (FAIL - false-positive test failures)
- Successful correction CI run: `51804600165` on commit `da5162dd320c9bf1b74f3a01cf3ca62cdc3f9cca` (PASS - test fixes and JSONL serialization corrections)
- Failed provenance gate run #147: `51806591609` on commit `c39e23c0a65ba8684d678b0b4832280ad3401dab` (FAIL - build-containers job failed, provenance origin validation rejected download-r2.pytorch.org)
- Failed provenance gate run #148: `51807353156` on commit `170f0ac7dc3f9727cab2fe2a257ba8b2355d7c06` (FAIL - build-containers job failed, heredoc/pipe input conflict in torch_provenance_check)
- Failed provenance gate run #149: `51808127089` on commit `b490644aa7d8e041e4b0f5f0b034726a453d55a5` (FAIL - build-containers job failed, same defects as #147 and #148)
- Successful provenance gate run #150: `51812927320` on commit `ca2c2505e4730d7f5c7aed7a7cfb0341a70e96fe` (PASS - all defects corrected and provenance checks passing; see documented assurance limitation)
- **Confirmed evidence run #151**: `51813777176` on commit `bc7dfd953f4893f105e208c1fe1b2ff3f31259d6` (PASS - provenance checks passed; service records below are bound to this run; see documented assurance limitation)
- Successful documentation verification run #152: `51815255374` on commit `bca3000943f7cd46a1cf12154d9b287c0c532a0f` (PASS)
- Successful documentation verification run #153: `51817592826` on commit `4c129b691cf805c6cd1333dcdcde59eb30166703` (PASS)
- Failed assurance integration run #154: `51823073319` on commit `262fe1ff9f920d70c3579e52bba5d3f71e15de58` (FAIL - `build-containers` JSONL validator required a top-level `python_version`; the emitter correctly provides `expected_python` and nested `runtime_verification.python_version`)
- **Latest verified implementation-evidence run #155**: `51844939600` on exact implementation commit `f8e0ded8eac1ffd86e2f15342d5bb9c5b73b84e2` (PASS - all three jobs passed; verified against live PR #22 and run evidence)
- **Documentation verification run #156**: `51852484917` on evidence-report commit `23de147ea56cf4221109381be8a34a12d2228c2a` (PASS - all three jobs passed; documentation-only verification)

## Latest verified implementation evidence (run #155)

Run #155 (`51844939600`, https://github.com/gm-prog/ares-platform/actions/runs/51844939600) tested the exact implementation commit `f8e0ded8eac1ffd86e2f15342d5bb9c5b73b84e2`, the verified PR #22 head at the time of evidence review. All three jobs passed:

- `lint-and-test`: PASS on Python `3.13.18`; support-floor assertion and configured Ruff scope passed; full suite `2151 passed, 9 skipped, 2 warnings`.
- `hook-governance-windows`: PASS on Python `3.13.17`; `39 passed`.
- `build-containers`: PASS; all four service images built and checked. In-image tests passed: incident `1110`, anomaly `127`, payment `3`, base `94` (`1334` total). Runtime and dependency checks and JSONL validation passed; the artifact contains `33` records across the four services with required stages and fields.

The run #155 evidence artifact is ID `17871102974`; verified ZIP SHA-256: `e94ee5516bb29e1adbb085fc8469a4ce1094264e45024959bfc6e4f53b363d3f`. Exact built service-image digests tested by run #155:

- Incident: `sha256:1c1b777470acd676fc4b9876b73ead074d04bc2c6c54f4430da7d2292c94ebbc`
- Anomaly: `sha256:899c1a87b543bd46b3aa9b2f450d7f71f5e4ef67de69ed8ceabb04da9c909eee`
- Payment: `sha256:fd8d0797635dc3827a5e936257a4aef32584437d1b6df06806c8d928c4cb1c59`
- Base: `sha256:ce3180aa96d5c5d3014ab450d529da98e384191cbc761321c83f19fa82c7f7d4`

These results are implementation evidence for `f8e0ded8eac1ffd86e2f15342d5bb9c5b73b84e2`. They do not describe or test the later documentation-only correction commit. Run #156 below passed on that documentation commit; run #155 does not establish formal Phase 0b acceptance. The separate Section 8 independent-review gate remains pending and not yet formally recorded.

## Documentation correction verification (run #156)

Run #156 (`51852484917`, https://github.com/gm-prog/ares-platform/actions/runs/51852484917) passed on the exact documentation-only evidence-report commit `23de147ea56cf4221109381be8a34a12d2228c2a` (parent `f8e0ded8eac1ffd86e2f15342d5bb9c5b73b84e2`). It verifies this report correction; it is not a new implementation change and does not establish formal Phase 0b acceptance.

- `lint-and-test`: PASS on Python `3.13.18`; configured Ruff scope passed; full suite `2151 passed, 9 skipped, 2 warnings`.
- `hook-governance-windows`: PASS; `39 passed`.
- `build-containers`: PASS; all four images built and in-image tests passed: incident `1110`, anomaly `127`, payment `3`, base `94`. All `33` JSONL evidence records validated.

Run #156 artifact: `phase-0b-runtime-evidence`, ID `17874910668`, size `1903` bytes. GitHub-reported artifact digest: `sha256:d828b847241073cc851ef8a9a788345196cdcec9a7f6d63d733a1e376b8e6c37`.

Built-image digests from the run #156 build job logs:

- Incident: `sha256:6c1b05f5ef6e8fe86b676c8207705b3cadf1083ea3f628c7fca6b731b64d4824`
- Anomaly: `sha256:2acca511479605680784fde9066ae03b3b253e86dda6580a6f442b18256692d8`
- Payment: `sha256:917fa1ed9358cee1a6e6773691c10c4b84a5cbdc5a2d1b8880c9c2a3d195bcc0`
- Base: `sha256:1745369bc945b4c605f307e7743e8cc623f1a3b65701caf4e1363be95bd7fe2c`

CI for evidence-report commit `23de147...` passed in run #156. The Section 8 independent review remains pending and not yet formally recorded.

PyTorch provenance assurance limitation: the pip install-report SHA-256 field is format-checked, but the installed runtime binary is not independently hashed against a separately pinned trusted digest. This remains a documented assurance limitation.

The four detailed service-image records below are historical run #151 evidence, populated from that CI run output and its downloaded runtime-evidence artifact. This artifact records
Phase 0b runtime-support alignment under the implementation authorization in
`review-artifacts/phase-0.28.2-implementation-authorization-proposal.md`
(Section 2.1 item 1, Section 5 Phase 0b, Section 6 item 6). It covers Phase 0b
only. It does not start Phase 1 and does not record any production deployment,
migration, DDL, identity, or production-state change.

CI run #156 on evidence-report commit `23de147ea56cf4221109381be8a34a12d2228c2a` passed all three jobs. Independent review under Section 8 remains a separate merge gate; this document does not assert that an independent review has occurred and does not merge the implementation PR.

## Authorization and evidence source

- Implementation authorization: merged PR #21 on `main` at
  `9641be7d138328620dce8a3a65e3afd22b709d13`; the authorization record is
  `review-artifacts/phase-0.28.2-implementation-authorization-proposal.md`.
- Implementation branch base: `9641be7d138328620dce8a3a65e3afd22b709d13`
  (`origin/main` at implementation start; branch
  `feat/phase-0b-runtime-alignment`).
- Evidence-generating CI run: `51794934336` on implementation commit
  `6eac99fe0626759f353cd8e6e77bd142ff739ae5`
- Verification CI run: `51795688589` on commit
  `e79777aed0913b68903c2b3b8692f66b692a76d8` (PASS)
- Follow-up verification CI run: `51802175347` on commit
  `8acca0e3fc7a5e1f33b6097592b9a5bbb78b95d1` (FAIL - false positives, corrected)
  (`https://github.com/gm-prog/ares-platform/actions/runs/51794934336`).
- CI workflow: `.github/workflows/ci.yml`.
- CI script: `scripts/ci/verify_service_images.sh`.
- CI job `build-containers` (job ID `160125335773`):
  `https://github.com/gm-prog/ares-platform/actions/runs/51794934336/job/160125335773`
  - Result: `success` (completed `2026-12-25T13:53:44Z`).
  - Downloaded job artifact: `phase-0b-runtime-evidence`
    (file `phase-0b-evidence.jsonl`).
- CI job `lint-and-test` (job ID `160124645140`): `success`.
  - Support-floor assertion passed on Python `3.13.18`.
  - `ruff check services/ scripts/`: `All checks passed!`.
  - Full test suite: `1992 passed, 9 skipped, 2 warnings in 54.87s` (CI run `51794934336`).
  - Correction CI run `51804600165`: `1999 passed, 9 skipped, 2 warnings` (7 additional tests for corrections A-F and JSONL serialization).
  - Provenance gate run #151 `51813777176`: `2024 passed, 9 skipped, 2 warnings` (16 PyTorch provenance tests including 9 regression tests).
- CI job `hook-governance-windows` (job ID `160124644978`): `success`;
  `scripts/test_git_hooks.py` on Python 3.13: `39 passed in 48.07s`.
  - Provenance gate run #151 `51813777176`: `39 passed` (Windows hook governance tests).
- Phase 0b runtime evidence artifact (run #151 `51813777176`):
  - Artifact ID: `17859890712`
  - Artifact SHA-256: `260a0f1a243438422a81dbded528b0c2d5439080f19b4cabfd084634b610c999`
  - Valid JSONL records: `33` (all required service/stage combinations present)
  - Contains PyTorch provenance-check record for anomaly_service (see documented assurance limitation)
- The CI script builds all four service images with `--pull --platform
  linux/amd64`, records each built image's exact image ID (`{{.Id}}`), checks
  the built platform, verifies the actual Python interpreter, `pip check`,
  production image isolation, and service-specific critical
  dependencies/behavior inside that exact image, and runs the service tests
  inside a temporary container layer derived from the exact production image
  digest. Test-only Python packages are installed into that ephemeral container
  layer from the service's `requirements-test.txt`; they are not part of the
  production image. Every CI evidence line is keyed by the service name and the
  exact built image digest.

Docker image IDs are content-addressable configuration digests that include
build metadata such as the image creation timestamp. A later rebuild of the
same source can therefore have a different image ID; every CI run binds its own
runtime/test results to the exact image ID it built and tested. The digests in
the four records below are the exact built service-image IDs tested by confirmed
CI run #151 (`51813777176`); run #143 digests are labeled historical only.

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
Any re-pin due by the Phase 0b exit gate is completed (none due). Ongoing
compliance requires each subsequent triggered/due re-pin (or an explicit "no
event yet due" entry) to be recorded in this artifact.

## Runtime selection evaluation (pre-CI discovery probes)

These are actual pre-implementation compatibility probes run in read-only
candidate containers against this worktree; they inform the runtime choice and
are superseded for acceptance by the CI in-image results bound to built
service-image digests below.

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

**Note on evidence sources:** The service image digests and test summaries below are drawn from multiple CI runs. Historical evidence from earlier runs (particularly run `51794934336` on commit `6eac99f`, run #143) is preserved for continuity and clearly labeled. The service records in this subsection are historical run #151 evidence; the latest verified implementation evidence is summarized above for run #155. Each record identifies its originating run. Service image digests are content-addressable and differ between runs due to build timestamps and metadata.

### 1. `incident_service`

- Built service image reference: `ares/incident-manager:ci`
- Built service image digest (exact image ID tested by CI run #151):
  `sha256:6ea1da9436d6ea5f804ca3382b3331c9d4711d90757043c196210225f861b129`
  (Run #151, commit `bc7dfd9`)
- Historical digest from run #143 (commit `6eac99f`):
  `sha256:59af31e367c0804189b9c840ca38e20fa39725bbf6d03bcc784d624a72ba32bf`
- Built platform verification: `linux/amd64` (recorded by CI `stage=built`).
- Base image reference and digest:
  `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a`
  (multi-arch manifest-list index digest; the tag includes patch version
  3.15.3). Stated separately from the built service-image digest above.
- Dockerfile: `services/incident_service/Dockerfile`
- Selected Python runtime: Python 3.15.3 (CPython).
- Selection rationale: Incident production dependencies (FastAPI, Uvicorn,
  Pydantic) resolve cleanly on Python 3.15.3; pre-CI probe shows `pip check`
  clean and all 1110 service tests pass. No direct dependency restricts this
  service below 3.15; 3.15.3 is the current supported official patch.
- Verified actual Python runtime inside built image (bound to built digest
  `sha256:6ea1da9...61b129` from run #151): Python `3.15.3` (`sys_version_info [3, 15, 3]`,
  full version `3.15.3 (main, Dec 19 2026, 03:00:16) [GCC 14.2.0]`), CPython,
  executable `/usr/local/bin/python`, platform
  `Linux-7.0.0-1024-azure-x86_64-with-glibc2.41` (CI `stage=runtime`).
- Resolved critical production dependencies (bound to built digest from run #151):
  `fastapi 0.168.5`, `pydantic 2.14.4`, `uvicorn 0.58.0` (CI
  `stage=critical_checks`). `services/incident_service/requirements.txt`
  contains only FastAPI, Uvicorn, and Pydantic production requirements.
- Production `pip check`: `No broken requirements found.` (CI
  `stage=pip_check`, bound to built digest from run #151).
- Production isolation check (test-only tooling absent): checked absent
  `pytest`, `httpx`; unexpected present `[]` (CI `stage=production_isolation`).
- In-image compatibility/smoke tests and results (bound to built digest from run #151):
  `python -m pytest services/incident_service -q` inside the built image after
  installing test-only dependencies into an ephemeral container layer from
  `services/incident_service/requirements-test.txt`; `pip check` also ran in
  that layer and passed. Result: `1110 passed, 1 warning in 7.48s`; production
  image digest after tests remained
  `sha256:6ea1da9436d6ea5f804ca3382b3331c9d4711d90757043c196210225f861b129`
  (CI run #151, `stage=in_image_tests`).
- Incident-specific SQLite diagnostics (Section 6 item 2, Choice 2; bound to
  built digest): Python `3.15.3`; `sqlite3.sqlite_version` `3.46.1`;
  `sqlite3.sqlite_version_info` `[3, 46, 1]`;
  `PRAGMA foreign_keys` returned `[0]` (this is the raw SQLite connection
  default; it does not reflect ARES application behavior, which may enable
  foreign key enforcement at the application layer); `json_valid('{}')`
  returned `1`; `PRAGMA user_version` returned `0`; route count `17` (CI
  `stage=critical_checks`). This diagnostic does not establish an ARES
  project-wide SQLite minimum; Choice 2 remains deferred/UNAPPROVED and no
  claim of execution on an older SQLite runtime is made.
- Re-pin policy and approval: owner-approved on-demand, per-image policy
  recorded in Section 3 Choice 6; effective `2026-12-25`; approver `gm-prog`,
  decision date `2026-12-25`. No re-pin event is yet due as of `2026-12-25`;
  initial base pin date `2026-12-25`.
- Evidence references (run #151): CI run `51813777176`
  (`https://github.com/gm-prog/ares-platform/actions/runs/51813777176`) job
  `build-containers` (`160185251487`) evidence lines `service=incident_service
  stage=base|built|runtime|pip_check|production_isolation|critical_checks|in_image_tests|complete`;
  workflow artifact `phase-0b-runtime-evidence` (artifact ID `17859890712`);
  Dockerfile
  `services/incident_service/Dockerfile`; requirements
  `services/incident_service/requirements.txt` and
  `services/incident_service/requirements-test.txt`; CI script
  `scripts/ci/verify_service_images.sh`.

### 2. `anomaly_service`

- Built service image reference: `ares/anomaly-detector:ci`
- Built service image digest (exact image ID tested by CI run #151):
  `sha256:a1e4eab92f2404d44cff7948dfee78332299503b92057a3475245eed9abfb137`
  (Run #151, commit `bc7dfd9`)
- Historical digest from run #143 (commit `6eac99f`):
  `sha256:23ea19b7f903b6a2f8f64b86662537d0ae5b968a278e977fe5ae03708b3486f9`
- Built platform verification: `linux/amd64` (recorded by CI `stage=built`).
- Base image reference and digest:
  `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a`
  (multi-arch manifest-list index digest; tag includes patch version 3.15.3).
  Stated separately from the built service-image digest above.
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
  `--index-url https://download.pytorch.org/whl/cpu` and
  `torch==2.16.0+cpu`. No unrelated dependency upgrade was made.
- Verified actual Python runtime inside built image (bound to built digest
  `sha256:a1e4eab...bfb137` from run #151): Python `3.15.3` (`sys_version_info [3, 15, 3]`,
  full version `3.15.3 (main, Dec 19 2026, 03:00:16) [GCC 14.2.0]`), CPython,
  executable `/usr/local/bin/python`, platform
  `Linux-7.0.0-1024-azure-x86_64-with-glibc2.41` (CI `stage=runtime`).
- Resolved critical production dependencies (bound to built digest from run #151):
  `fastapi 0.168.5`, `numpy 2.5.5`, `pydantic 2.14.4`,
  `torch 2.16.0+cpu`, `uvicorn 0.58.0` (CI `stage=critical_checks`).
- CPU PyTorch verification inside built image (bound to built digest):
  `torch.__version__ == "2.16.0+cpu"`; installed `torch` distribution version
  `2.16.0+cpu`; `torch.version.cuda` `null` (Python `None`);
  `torch.cuda.is_available()` `false`; CUDA/NVIDIA/triton distributions `[]`;
  `MetricAutoencoder` forward output shape `[1, 2]`; route count `7` (CI
  `stage=critical_checks`). These checks assert CPU-only behavior inside the
  exact built image.
- Production `pip check`: `No broken requirements found.` (CI
  `stage=pip_check`, bound to built digest).
- Production isolation check (test-only tooling absent): checked absent
  `pytest`, `httpx`, `requests`; unexpected present `[]` (CI
  `stage=production_isolation`). `requests` is test-only for
  `scripts.payment_telemetry` imports and is not a production anomaly
  requirement.
- In-image compatibility/smoke tests and results (bound to built digest
  from run #151):
  `python -m pytest services/anomaly_service -q` inside the built image after
  installing test-only dependencies into an ephemeral container layer from
  `services/anomaly_service/requirements-test.txt`; `pip check` also ran in
  that layer and passed. Result: `127 passed, 1 warning in 2.61s`; production
  image digest after tests remained
  `sha256:a1e4eab92f2404d44cff7948dfee78332299503b92057a3475245eed9abfb137`
  (CI run #151 `stage=in_image_tests`).
- CPU PyTorch provenance (from run #151 artifact): `torch==2.16.0+cpu`;
  wheel filename `torch-2.16.0+cpu-cp315-cp315-manylinux_2_28_x86_64.whl`;
  wheel SHA-256 `c04dcb9e8ec0660a8f71424c22969d3ac023a5f0e216d085aef4d4f80f139b9c`;
  Python tag `cp315`; platform tag `manylinux_2_28_x86_64`; CUDA unavailable;
  no CUDA/NVIDIA/triton distributions present; model forward pass succeeded.
  The Docker build checked the wheel against the official PyTorch CPU index; the installed runtime binary is not independently hashed against a separately pinned trusted digest.
- Re-pin policy and approval: owner-approved on-demand, per-image policy
  recorded in Section 3 Choice 6; effective `2026-12-25`; approver `gm-prog`,
  decision date `2026-12-25`. No re-pin event is yet due as of `2026-12-25`;
  initial base pin date `2026-12-25`.
- Evidence references (run #151): CI run `51813777176`
  (`https://github.com/gm-prog/ares-platform/actions/runs/51813777176`) job
  `build-containers` (`160185251487`) evidence lines `service=anomaly_service
  stage=base|built|runtime|pip_check|production_isolation|critical_checks|in_image_tests|torch_provenance|complete`;
  workflow artifact `phase-0b-runtime-evidence` (artifact ID `17859890712`);
  Dockerfile `services/anomaly_service/Dockerfile`; requirements
  `services/anomaly_service/requirements.txt`,
  `services/anomaly_service/requirements-torch-cpu.txt`, and
  `services/anomaly_service/requirements-test.txt`; CI script
  `scripts/ci/verify_service_images.sh`.

### 3. `payment_service`

- Built service image reference: `ares/payment-target:ci`
- Built service image digest (exact image ID tested by CI run #151):
  `sha256:9ed55b3d1ccd8f0d6b3c2ccc9313cb64c0f563b0c40333fd5542a7b26193fbbe`
  (Run #151, commit `bc7dfd9`)
- Historical digest from run #143 (commit `6eac99f`):
  `sha256:2c00a4761f38d09bae003deb2cfa167c12a533acf35e2c5beaa0a960f436571a`
- Built platform verification: `linux/amd64` (recorded by CI `stage=built`).
- Base image reference and digest:
  `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a`
  (multi-arch manifest-list index digest; tag includes patch version 3.15.3).
  Stated separately from the built service-image digest above.
- Dockerfile: `services/payment_service/Dockerfile`
- Selected Python runtime: Python 3.15.3 (CPython).
- Selection rationale: Payment production dependencies (FastAPI, Uvicorn,
  Pydantic, Requests) resolve cleanly on Python 3.15.3; pre-CI probe shows
  `pip check` clean and all 3 service tests pass. No direct dependency
  restricts this service below 3.15; 3.15.3 is the current supported official
  patch.
- Verified actual Python runtime inside built image (bound to built digest
  `sha256:9ed55b3...93fbbe`): Python `3.15.3` (`sys_version_info [3, 15, 3]`,
  full version `3.15.3 (main, Dec 19 2026, 03:00:16) [GCC 14.2.0]`), CPython,
  executable `/usr/local/bin/python`, platform
  `Linux-7.0.0-1024-azure-x86_64-with-glibc2.41` (CI `stage=runtime`).
- Resolved critical production dependencies (bound to built digest):
  `fastapi 0.168.5`, `pydantic 2.14.4`, `requests 2.34.2`,
  `uvicorn 0.58.0` (CI `stage=critical_checks`); route count `8`.
- Production `pip check`: `No broken requirements found.` (CI
  `stage=pip_check`, bound to built digest).
- Production isolation check (test-only tooling absent): checked absent
  `pytest`; unexpected present `[]` (CI `stage=production_isolation`).
- In-image compatibility/smoke tests and results (bound to built digest
  from run #151):
  `python -m pytest services/payment_service/test_payment.py -q` inside the
  built image after copying the test file and installing test-only dependencies
  into an ephemeral container layer from
  `services/payment_service/requirements-test.txt`; `pip check` also ran in
  that layer and passed. Result: `3 passed, 1 warning in 0.40s`; production
  image digest after tests remained
  `sha256:9ed55b3d1ccd8f0d6b3c2ccc9313cb64c0f563b0c40333fd5542a7b26193fbbe`
  (CI run #151, `stage=in_image_tests`).
- Re-pin policy and approval: owner-approved on-demand, per-image policy
  recorded in Section 3 Choice 6; effective `2026-12-25`; approver `gm-prog`,
  decision date `2026-12-25`. No re-pin event is yet due as of `2026-12-25`;
  initial base pin date `2026-12-25`.
- Evidence references (run #151): CI run `51813777176`
  (`https://github.com/gm-prog/ares-platform/actions/runs/51813777176`) job
  `build-containers` (`160185251487`) evidence lines `service=payment_service
  stage=base|built|runtime|pip_check|production_isolation|critical_checks|in_image_tests|complete`;
  workflow artifact `phase-0b-runtime-evidence` (artifact ID `17859890712`);
  Dockerfile
  `services/payment_service/Dockerfile`; requirements
  `services/payment_service/requirements.txt` and
  `services/payment_service/requirements-test.txt`; CI script
  `scripts/ci/verify_service_images.sh`.

### 4. `base_service`

- Built service image reference: `ares/base-service:ci`
- Built service image digest (exact image ID tested by CI run #151):
  `sha256:2e57c48c56d346baca5a9db8a2ca28d8a512bcd77403bd36ffc3e18e38487fa9`
  (Run #151, commit `bc7dfd9`; restores the eight hex characters omitted in `262fe1f`)
- Historical digest from run #143 (commit `6eac99f`):
  `sha256:e3bc575a597a8c21562b90135f45864f4375813aa4814844a8ff9588762a14c7`
- Built platform verification: `linux/amd64` (recorded by CI `stage=built`).
- Base image reference and digest:
  `python:3.14.11-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0`
  (multi-arch manifest-list index digest; tag includes patch version 3.14.11).
  Stated separately from the built service-image digest above.
- Dockerfile: `services/base_service/Dockerfile`
- Selected Python runtime: Python 3.14.11 (CPython).
- Selection rationale: Base production suites pass identically on 3.13.18,
  3.14.11, and 3.15.3, but direct dependencies `prometheus-client 0.27.0`,
  `prometheus-fastapi-instrumentator 8.1.1`, `python-json-logger 4.2.0`, and
  `httpx 0.29.0` publish Python classifiers only through Python 3.14
  (no Python 3.15 classifier). 3.14.11 is therefore the conservative
  evidence-based supported runtime rather than blindly selecting newest.
- Verified actual Python runtime inside built image (bound to built digest
  `sha256:2e57c48...87fa9`): Python `3.14.11` (`sys_version_info [3, 14, 11]`,
  full version `3.14.11 (main, Dec 19 2026, 03:01:15) [GCC 14.2.0]`), CPython,
  executable `/usr/local/bin/python`, platform
  `Linux-7.0.0-1024-azure-x86_64-with-glibc2.41` (CI `stage=runtime`).
- Resolved critical production dependencies (bound to built digest):
  `fastapi 0.168.5`, `httpx 0.29.0`, `prometheus-client 0.27.0`,
  `prometheus-fastapi-instrumentator 8.1.1`, `pydantic 2.14.4`,
  `python-json-logger 4.2.0`, `uvicorn 0.58.0` (CI `stage=critical_checks`);
  route count `8`.
- Production `pip check`: `No broken requirements found.` (CI
  `stage=pip_check`, bound to built digest).
- Production isolation check (test-only tooling absent): checked absent
  `pytest`; unexpected present `[]` (CI `stage=production_isolation`).
- In-image compatibility/smoke tests and results (bound to built digest
  from run #151):
  `python -m pytest test_chaos.py -q` inside the built image after copying the
  test file and installing test-only dependencies into an ephemeral container
  layer from `services/base_service/requirements-test.txt`; `pip check` also
  ran in that layer and passed. Result: `94 passed, 2 warnings in 0.80s`;
  production image digest after tests remained
  `sha256:2e57c48c56d346baca5a9db8a2ca28d8a512bcd77403bd36ffc3e18e38487fa9`
  (CI run #151, `stage=in_image_tests`).
- Re-pin policy and approval: owner-approved on-demand, per-image policy
  recorded in Section 3 Choice 6; effective `2026-12-25`; approver `gm-prog`,
  decision date `2026-12-25`. No re-pin event is yet due as of `2026-12-25`;
  initial base pin date `2026-12-25`.
- Evidence references (run #151): CI run `51813777176`
  (`https://github.com/gm-prog/ares-platform/actions/runs/51813777176`) job
  `build-containers` (`160185251487`) evidence lines `service=base_service
  stage=base|built|runtime|pip_check|production_isolation|critical_checks|in_image_tests|complete`;
  workflow artifact `phase-0b-runtime-evidence` (artifact ID `17859890712`);
  Dockerfile
  `services/base_service/Dockerfile`; requirements
  `services/base_service/requirements.txt` and
  `services/base_service/requirements-test.txt`; CI script
  `scripts/ci/verify_service_images.sh`.

## Phase 0b Section 6 item 6 acceptance evidence matrix

**Note:** Evidence is drawn from multiple CI runs. Runs #151–#154 and run #143 remain historical records. The latest verified implementation evidence is run #155 (`51844939600`, commit `f8e0ded8eac1ffd86e2f15342d5bb9c5b73b84e2`), summarized above; the detailed matrix below retains its run #151 historical references.

| Requirement field | Status | Evidence |
| --- | --- | --- |
| `pyproject.toml` support floor `requires-python >=3.13` | PASS | Config diff; CI support-floor assertion passed on Python 3.13.18 |
| Ruff/Black targets aligned to 3.13 | PASS | `pyproject.toml`; CI support-floor assertion and `ruff check` passed |
| CI executes on decided floor (Python 3.13) | PASS | `lint-and-test` passed 2024 tests on Python 3.13 (run #151); `hook-governance-windows` passed 39 tests on Python 3.13 |
| No Python 3.10 in CI/container definitions | PASS | CI and all four Dockerfiles updated; no EOL risk record needed |
| All four Dockerfiles updated to per-service digest-pinned Python runtime | PASS | Four Dockerfiles pinned by manifest digest; CI base-reference checks and runtime verifications passed |
| CI builds all four service images on `linux/amd64` | PASS | CI run #151 `build-containers` built and recorded all four built platform `linux/amd64` digests (run #151) |
| In-image compatibility/smoke tests for each exact built image digest | PASS | Incident 1110 passed, Anomaly 127 passed, Payment 3 passed, Base 94 passed; each recorded against its exact built digest from run #151; digest unchanged after tests |
| Verified actual Python runtime inside each built image, bound to exact digest | PASS | CI `stage=runtime` from run #151: Incident/Anomaly/Payment 3.15.3, Base 3.14.11, all bound to the exact built digests from run #151 |
| Built service-image reference/digest recorded separately from base reference/digest | PASS | Four service records above (run #151 digests with historical run #143 digests preserved) |
| Resolved critical dependency versions verified through builds/tests | PASS | CI `stage=critical_checks` and `pip check` for each image (run #151) |
| Anomaly CPU PyTorch verification inside built image | PASS | `torch 2.16.0+cpu`, `torch.version.cuda` None, CUDA unavailable, no CUDA/NVIDIA/triton distributions, model forward shape `[1, 2]`, `pip check` clean, tests 127 passed (run #151 with verified provenance) |
| Test-only dependencies kept out of production images | PASS | `requirements-test.txt` installed only in ephemeral layers; production isolation checks found no test-only modules (`pytest`, and `httpx`/`requests` where applicable) |
| Incident SQLite diagnostics bound to exact built digest | PASS | CI `stage=critical_checks`: Python 3.15.3, SQLite 3.46.1 (`[3, 46, 1]`), PRAGMAs `[0]`, `1`, `0`, route count 17 (diagnostic only; no project-wide SQLite minimum) |
| Owner-approved on-demand per-image re-pin policy and approval recorded | PASS | Section 3 Choice 6 policy; approver `gm-prog`; decision/effective date `2026-12-25`; initial pins current; no re-pin yet due |
| Initial-compliance re-pin requirement (any re-pin due by exit gate completed) | PASS | No re-pin event yet due as of `2026-12-25`; current official manifests pinned and verified |
| Full existing suite green at base plus new CI checks | PASS | CI run #151: full suite 2024 passed, 9 skipped; `build-containers` in-image checks passed; Python 3.13 floor verified; PyTorch provenance checks passed, subject to the documented assurance limitation |

**Historical Phase 0b Section 6 item 6 evidence status: PASS for CI run #151 (`51813777176`).** Run #155 remains the latest verified implementation-evidence run and passed all three jobs on `f8e0ded8eac1ffd86e2f15342d5bb9c5b73b84e2`. Documentation-only evidence-report commit `23de147ea56cf4221109381be8a34a12d2228c2a` passed all three CI jobs in run #156 (`51852484917`). The separate Section 8 independent review remains pending and not yet formally recorded. This evidence report does not declare Phase 0b formally accepted.
