"""Capability-interface and registry-shape tests.

These tests prove separation of capabilities, not the existence of any
implementation. Every object used here is a local test double.
"""

from __future__ import annotations

import inspect
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from services.incident_service import execution_capabilities as capabilities
from services.incident_service import operation_registry as registry
from services.incident_service.execution_contracts import (
    ExpectedPostcondition,
    OperationPrecondition,
)

T0 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)


class DummyTargetReader:
    def read_target_state(self, target):
        return None


class DummyClock:
    def now_utc(self):
        return T0

    def monotonic_seconds(self):
        return 0.0


class DummyAuditAppender:
    def append(self, event):
        return None


class DummyReconciliationStore:
    def get_reconciliation(self, reconciliation_id):
        return None

    def get_execution_outcome(self, execution_id):
        return None

    def save_reconciliation(self, reconciliation):
        return None

    def save_resolution(self, resolution):
        return None


class DummyDispatcher:
    def dispatch(self, *, intent, execution_id, attempt_id):
        return None


class DummyIdentityProvider:
    def provider_id(self):
        return "test.trusted-identity"

    def resolve_actor(self):
        return None


class DummyVerifier:
    def strategy_id(self):
        return "verifier.simulated.marker"

    def strategy_version(self):
        return 1

    def verify(self, *, intent, execution_id, attempt_id, reader):
        return None


def test_protocols_accept_minimal_implementations() -> None:
    assert isinstance(DummyIdentityProvider(), capabilities.IdentityProvider)
    assert isinstance(DummyDispatcher(), capabilities.OperationDispatcher)
    assert isinstance(DummyTargetReader(), capabilities.TargetReader)
    assert isinstance(DummyVerifier(), capabilities.Verifier)
    assert isinstance(DummyAuditAppender(), capabilities.AuditAppender)
    assert isinstance(
        DummyReconciliationStore(), capabilities.ReconciliationStore
    )
    assert isinstance(DummyClock(), capabilities.ExecutionClock)


def test_protocols_reject_objects_missing_a_capability() -> None:
    class Empty:
        pass

    assert not isinstance(Empty(), capabilities.TargetReader)
    assert not isinstance(Empty(), capabilities.ReconciliationStore)
    assert not isinstance(DummyTargetReader(), capabilities.ReconciliationStore)
    assert not isinstance(DummyAuditAppender(), capabilities.Verifier)


def test_reconciliation_store_surface_is_narrow() -> None:
    methods = {
        name
        for name, _ in inspect.getmembers(
            capabilities.ReconciliationStore, predicate=inspect.isfunction
        )
        if not name.startswith("_")
    }
    assert methods == {
        "get_reconciliation",
        "get_execution_outcome",
        "save_reconciliation",
        "save_resolution",
    }
    for forbidden in (
        "dispatch",
        "execute",
        "apply",
        "create_attempt",
        "save_attempt",
        "update_execution_outcome",
        "append_audit_event",
        "get_store",
        "connection",
    ):
        assert forbidden not in methods


def test_reconciliation_dependencies_are_closed() -> None:
    fields = set(capabilities.ReconciliationDependencies.model_fields)
    assert fields == {"contract_version", *capabilities.RECONCILIATION_CAPABILITIES}
    assert fields == {
        "contract_version",
        "target_reader",
        "reconciliation_store",
        "clock",
        "audit_appender",
    }
    for forbidden in (
        "operation_dispatcher",
        "dispatcher",
        "adapter",
        "registry",
        "store",
        "execution_store",
        "incident_store",
        "provider",
        "policy",
    ):
        assert forbidden not in fields

    dependencies = capabilities.ReconciliationDependencies(
        target_reader=DummyTargetReader(),
        reconciliation_store=DummyReconciliationStore(),
        clock=DummyClock(),
        audit_appender=DummyAuditAppender(),
    )
    assert isinstance(dependencies.target_reader, DummyTargetReader)

    with pytest.raises(ValidationError):
        capabilities.ReconciliationDependencies(
            target_reader=DummyTargetReader(),
            reconciliation_store=DummyReconciliationStore(),
            clock=DummyClock(),
            audit_appender=DummyAuditAppender(),
            dispatcher=DummyDispatcher(),
        )
    # A write/dispatch capability is not a read-only target reader.
    with pytest.raises(ValidationError):
        capabilities.ReconciliationDependencies(
            target_reader=DummyDispatcher(),
            reconciliation_store=DummyReconciliationStore(),
            clock=DummyClock(),
            audit_appender=DummyAuditAppender(),
        )


def test_verifier_receives_a_read_only_target_reader() -> None:
    parameters = inspect.signature(capabilities.Verifier.verify).parameters
    assert "reader" in parameters
    for forbidden in ("dispatcher", "adapter", "store", "connection"):
        assert forbidden not in parameters


def test_no_execution_capability_is_implemented_in_this_milestone() -> None:
    # The only classes in the capability module are Protocols and the closed
    # dependency container.
    allowed = {
        "AuditAppender",
        "ExecutionClock",
        "IdentityProvider",
        "OperationDispatcher",
        "ReconciliationDependencies",
        "ReconciliationStore",
        "TargetReader",
        "Verifier",
    }
    defined = {
        name
        for name, value in vars(capabilities).items()
        if isinstance(value, type) and value.__module__ == capabilities.__name__
    }
    assert defined == allowed


def _registry_entry_payload(**overrides):
    payload = {
        "operation_id": "simulated.set_marker",
        "operation_version": 1,
        "parameters_schema_version": 1,
        "required_parameters": ("marker_value",),
        "target_type": "simulated_target",
        "allowed_environments": ("simulation",),
        "preconditions": (
            OperationPrecondition(
                precondition_id="pre-target-version",
                field="target_version",
                expected=1,
            ),
        ),
        "expected_postconditions": (
            ExpectedPostcondition(
                postcondition_id="post-marker",
                field="current_marker",
                expected="ok",
            ),
        ),
        "verifier_strategy_id": "verifier.simulated.marker",
        "verifier_strategy_version": 1,
        "policy_version": "0.28.1",
        "dispatch_timeout_ms": 5_000,
        "verification_timeout_ms": 10_000,
        "material_incident_fields": (
            "incident_id",
            "incident_version",
            "incident_status",
            "service_name",
            "environment",
            "target_id",
            "target_version",
            "target_current_marker",
        ),
        "required_capabilities": (
            "operation_dispatcher",
            "target_reader",
            "verifier",
            "audit_appender",
        ),
    }
    payload.update(overrides)
    return payload


def test_registry_is_empty_and_not_enabled() -> None:
    assert registry.REGISTERED_OPERATIONS == ()
    assert registry.REGISTRY_EXECUTION_ENABLED is False
    assert isinstance(registry.REGISTERED_OPERATIONS, tuple)


def test_registry_entry_shape_has_no_executable_fields() -> None:
    entry = registry.OperationRegistryEntry(**_registry_entry_payload())
    assert entry.enabled is False
    assert entry.execution_profile == "simulation_only"
    assert entry.max_attempts == 1
    for forbidden in (
        "adapter",
        "adapter_factory",
        "handler",
        "callable",
        "import_path",
        "module",
        "function",
        "execute",
        "dispatch",
        "target_url",
        "url",
        "command",
    ):
        assert forbidden not in registry.OperationRegistryEntry.model_fields


def test_registry_entry_cannot_be_enabled_or_skip_declarations() -> None:
    with pytest.raises(ValidationError):
        registry.OperationRegistryEntry(
            **_registry_entry_payload(enabled=True)
        )
    with pytest.raises(ValidationError):
        registry.OperationRegistryEntry(
            **_registry_entry_payload(execution_profile="production")
        )
    with pytest.raises(ValidationError):
        registry.OperationRegistryEntry(
            **_registry_entry_payload(
                material_incident_fields=("incident_id",)
            )
        )
    with pytest.raises(ValidationError):
        registry.OperationRegistryEntry(
            **_registry_entry_payload(required_capabilities=("target_reader",))
        )


def test_typed_operation_parameters_are_bounded_and_versioned() -> None:
    parameters = registry.SimulatedSetMarkerParameters(marker_value="ok")
    assert parameters.parameters_schema_version == 1
    with pytest.raises(ValidationError):
        registry.SimulatedSetMarkerParameters(marker_value="x" * 201)
    with pytest.raises(ValidationError):
        registry.SimulatedSetMarkerParameters(marker_value="ok", url="http://x")
    with pytest.raises(ValidationError):
        registry.SimulatedSetMarkerParameters(
            marker_value="ok", parameters_schema_version=2
        )


class CompositeTargetReaderDispatcher:
    """One object exposing both the read-only reader and the dispatch shapes.

    Python Protocols are structural: nothing stops a single object from
    satisfying several capability shapes at once.
    """

    def read_target_state(self, target):
        return None

    def dispatch(self, *, intent, execution_id, attempt_id):
        return None


def test_a_composite_object_structurally_satisfies_both_protocols() -> None:
    # This is the documented limitation: protocols check shape, not isolation.
    composite = CompositeTargetReaderDispatcher()
    assert isinstance(composite, capabilities.TargetReader)
    assert isinstance(composite, capabilities.OperationDispatcher)

    dependencies = capabilities.ReconciliationDependencies(
        target_reader=composite,
        reconciliation_store=DummyReconciliationStore(),
        clock=DummyClock(),
        audit_appender=DummyAuditAppender(),
    )
    # The closed container limits the declared references, not the object's
    # surface: the referenced reader still carries dispatch capability.
    assert isinstance(dependencies.target_reader, CompositeTargetReaderDispatcher)
    assert hasattr(dependencies.target_reader, "dispatch")

    with pytest.raises(ValidationError):
        capabilities.ReconciliationDependencies(
            target_reader=composite,
            reconciliation_store=DummyReconciliationStore(),
            clock=DummyClock(),
            audit_appender=DummyAuditAppender(),
            dispatcher=composite,
        )


def test_capability_docs_state_protocols_are_not_a_sandbox() -> None:
    docstring = (capabilities.__doc__ or "").lower()
    assert "not a sandbox" in docstring
    # Real isolation is deferred to wrappers or a process/service boundary.
    assert "process" in docstring
