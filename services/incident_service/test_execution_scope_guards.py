"""Phase 0.28.1 scope guards.

Prove what this milestone does *not* add: no Phase 0.28 mutation routes, no
persistence or SQL, no executable registry entry, no operation implementation,
and no change to Phase 0.25-0.27 hashes or the non-executable plan contract.
"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path
from typing import get_args

from services.incident_service import execution_canonical
from services.incident_service import operation_registry as registry
from services.incident_service import remediation_planning
from services.incident_service import investigation
from services.incident_service import main as incident_main
from services.incident_service.main import app
from services.incident_service.schemas import RemediationPlan, RemediationPlanStep

SERVICE_MODULE_DIR = Path(incident_main.__file__).parent

NEW_MODULE_NAMES = (
    "execution_canonical.py",
    "execution_capabilities.py",
    "execution_contracts.py",
    "execution_policy.py",
    "execution_state.py",
    "operation_registry.py",
)
NEW_SOURCES = [SERVICE_MODULE_DIR / name for name in NEW_MODULE_NAMES]

#: Path fragments that would indicate a Phase 0.28 mutation surface.
FORBIDDEN_ROUTE_FRAGMENTS = (
    "proposal",
    "approval",
    "cancel",
    "execution",
    "attempt",
    "recovery",
    "reconcil",
    "dispatch",
    "verify",
    "verification",
    "policy",
    "idempot",
)

#: The complete mutation surface, all pre-existing in Phase 0.24.
ALLOWED_MUTATION_ROUTES = {
    ("POST", "/api/v1/telemetry/observations"),
    ("POST", "/api/v1/alerts"),
    ("POST", "/api/v1/incidents/{incident_id}/transitions"),
}

#: Pre-existing read-only routes that must remain intact.
PRESERVED_READ_ONLY_ROUTES = {
    "/healthz",
    "/metrics",
    "/api/v1/incidents/state-machine",
    "/api/v1/telemetry/observations",
    "/api/v1/telemetry/observations/{observation_id}",
    "/api/v1/incidents",
    "/api/v1/incidents/{incident_id}",
    "/api/v1/incidents/{incident_id}/evidence",
    "/api/v1/incidents/{incident_id}/investigation",
    "/api/v1/incidents/{incident_id}/remediation-plan",
}


def _route_pairs() -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for route in app.routes:
        path = getattr(route, "path", None)
        for method in getattr(route, "methods", None) or ():
            if path is not None:
                pairs.add((method, path))
    return pairs


def test_new_guard_modules_exist() -> None:
    assert all(path.exists() for path in NEW_SOURCES)


def test_no_phase_028_mutation_routes_exist() -> None:
    pairs = _route_pairs()
    mutations = {
        (method, path)
        for method, path in pairs
        if method in {"POST", "PUT", "PATCH", "DELETE"}
    }
    assert mutations == ALLOWED_MUTATION_ROUTES
    for method, path in pairs:
        lowered = path.lower()
        for fragment in FORBIDDEN_ROUTE_FRAGMENTS:
            assert fragment not in lowered, (method, path, fragment)


def test_openapi_documents_no_phase_028_mutation_routes() -> None:
    schema = app.openapi()
    for path, operations in schema["paths"].items():
        lowered = path.lower()
        for fragment in FORBIDDEN_ROUTE_FRAGMENTS:
            assert fragment not in lowered, (path, fragment)
        mutation_methods = {
            method for method in operations if method in {"post", "put", "patch", "delete"}
        }
        if mutation_methods:
            assert (path, mutation_methods) in [
                ("/api/v1/telemetry/observations", {"post"}),
                ("/api/v1/alerts", {"post"}),
                ("/api/v1/incidents/{incident_id}/transitions", {"post"}),
            ]
    assert set(PRESERVED_READ_ONLY_ROUTES) <= set(schema["paths"])
    for path in PRESERVED_READ_ONLY_ROUTES:
        if path in {mutation_path for _, mutation_path in ALLOWED_MUTATION_ROUTES}:
            continue
        assert "get" in schema["paths"][path], path


def test_no_executable_registry_registration() -> None:
    assert registry.REGISTERED_OPERATIONS == ()
    assert registry.REGISTRY_EXECUTION_ENABLED is False
    for forbidden in (
        "register_operation",
        "execute",
        "dispatch",
        "run_operation",
        "apply_operation",
        "invoke_operation",
    ):
        assert not hasattr(registry, forbidden)

    tree = ast.parse(
        (SERVICE_MODULE_DIR / "operation_registry.py").read_text(encoding="utf-8")
    )
    module_level_functions = {
        node.name for node in tree.body if isinstance(node, ast.FunctionDef)
    }
    assert module_level_functions == set()
    class_names = {
        node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
    }
    assert class_names == {"OperationRegistryEntry", "SimulatedSetMarkerParameters"}
    assert registry.OperationRegistryEntry.model_fields["enabled"].default is False


def test_no_operation_adapter_or_dispatch_implementation_exists() -> None:
    executable_modules = [
        path for path in NEW_SOURCES if path.name != "execution_capabilities.py"
    ]
    forbidden_function_names = {"dispatch", "execute", "apply", "invoke"}
    forbidden_class_suffixes = ("Adapter", "Dispatcher", "Coordinator", "Engine")
    for path in executable_modules:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                assert node.name not in forbidden_function_names, (path.name, node.name)
            if isinstance(node, ast.ClassDef):
                assert not node.name.endswith(forbidden_class_suffixes), (
                    path.name,
                    node.name,
                )

    # In the capability module, the only dispatch/verify bodies are Protocol
    # stubs: the containing class must directly inherit Protocol.
    capability_tree = ast.parse(
        (SERVICE_MODULE_DIR / "execution_capabilities.py").read_text(encoding="utf-8")
    )
    for node in ast.walk(capability_tree):
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef):
                    assert any(
                        getattr(base, "id", getattr(base, "attr", "")) == "Protocol"
                        for base in node.bases
                    ), (node.name, item.name)


def test_new_modules_introduce_no_persistence_or_sql() -> None:
    allowed_roots = {
        "__future__",
        "collections",
        "datetime",
        "hashlib",
        "json",
        "typing",
        "unicodedata",
        "pydantic",
        "services",
    }
    for path in NEW_SOURCES:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.level == 0:
                    roots.add(node.module.split(".")[0])
                assert "store" not in node.module, (path.name, node.module)
                assert "main" not in node.module, (path.name, node.module)
        assert roots <= allowed_roots, (path.name, sorted(roots - allowed_roots))
        upper = source.upper()
        for sql_marker in ("SQLITE3", "CREATE TABLE", "INSERT INTO", "BEGIN IMMEDIATE"):
            assert sql_marker not in upper, (path.name, sql_marker)


def test_phase_027_plan_remains_non_executable() -> None:
    for model, field_name in (
        (RemediationPlan, "remediation_authorized"),
        (RemediationPlan, "execution_allowed"),
        (RemediationPlanStep, "execution_allowed"),
    ):
        field = model.model_fields[field_name]
        assert get_args(field.annotation) == (False,)
        assert field.default is False
    step_approval = RemediationPlanStep.model_fields["human_approval_required"]
    assert get_args(step_approval.annotation) == (True,)
    for model in (RemediationPlan, RemediationPlanStep):
        for forbidden in ("execute", "dispatch", "adapter", "command"):
            assert forbidden not in model.model_fields


def test_phase_025_to_027_hash_semantics_are_unchanged() -> None:
    body = {
        "b": 1,
        "a": [2, {"d": None, "c": "\u00e9"}],
        "evidence_sha256": "ignored-by-the-evidence-helper",
    }
    # Documented Phase 0.25 canonical form: compact, sorted, UTF-8 characters
    # preserved, with the evidence hash excluded from the content.
    expected = '{"a":[2,{"c":"\u00e9","d":null}],"b":1}'
    assert incident_main.canonical_evidence_json(body) == expected
    assert incident_main.evidence_sha256(body) == hashlib.sha256(
        expected.encode("utf-8")
    ).hexdigest()

    # Phase 0.26 and 0.27 use the same unversioned canonical encoding.
    full_body = '{"a":[2,{"c":"\u00e9","d":null}],"b":1,"evidence_sha256":"ignored-by-the-evidence-helper"}'
    assert investigation._investigation_sha256(body) == hashlib.sha256(
        full_body.encode("utf-8")
    ).hexdigest()
    assert remediation_planning._sha256(body) == hashlib.sha256(
        full_body.encode("utf-8")
    ).hexdigest()

    # The execution-domain hash is a separate, versioned domain; it never
    # silently reinterprets an existing phase's digest.
    assert execution_canonical.canonical_sha256(
        body, record_type="evidence-snapshot", contract_version=1
    ) != incident_main.evidence_sha256(body)
    assert execution_canonical.CANONICAL_JSON_VERSION != incident_main.EVIDENCE_HASH_ALGORITHM


def test_no_execution_contract_is_exposed_by_the_http_app() -> None:
    schema = app.openapi()
    component_names = set(schema.get("components", {}).get("schemas", {}))
    for execution_model in (
        "OperationProposal",
        "OperationApproval",
        "AttemptMarker",
        "ExecutionRecord",
        "ExecutionOutcomeRecord",
        "ExecutionReconciliation",
        "AuditEvent",
        "RequestIdempotencyRecord",
    ):
        assert execution_model not in component_names
