"""Phase 0.28.1 capability interfaces (contracts only).

These protocols describe the capabilities later milestones will implement. No
identity provider, dispatcher, adapter, verifier, reconciliation service, or
store is implemented here, and nothing in this module performs I/O.

Capability separation is intentional and explicit:

* an operation adapter will receive only a narrow simulated-target write
  capability, never the operational incident store;
* verification reads fresh target state through a separately constructed
  read-only :class:`TargetReader`;
* reconciliation receives only a read-only target reader, a reconciliation
  record store, an injected clock, and an audit appender. It never receives a
  dispatcher, an adapter, an operation-registry execute capability, a provider
  write client, or a generic store. :class:`ReconciliationDependencies` makes
  that boundary a testable contract rather than developer convention.

**A Protocol is a shape, not a sandbox.** Conformance here is structural
`typing` subtyping: it validates the capability shape and makes dependencies
explicit for in-process composition. It does not sandbox an object, enforce
method-level isolation, or prove that an object cannot expose additional
capabilities. One object may implement both :class:`TargetReader` and
:class:`OperationDispatcher`, and :class:`ReconciliationDependencies` cannot
prevent a referenced concrete object from carrying `dispatch()` as well; it only
fixes the declared reference set to target reader, reconciliation store, clock,
and audit appender. Stronger isolation requires dedicated narrow wrappers owned
by the coordinator, or a separate process/service boundary with OS/runtime
isolation. Phase 0.28.1 builds neither.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import ConfigDict

from .execution_contracts import (
    ActorContext,
    AuditEvent,
    DispatchResult,
    ExecutionOutcomeRecord,
    ExecutionReconciliation,
    ExecutionVerification,
    ImmutableContract,
    OperationIntent,
    OperationTarget,
    ObservedTargetState,
    ReconciliationResolutionRecord,
)

#: The complete reconciliation capability set. Nothing else may be injected.
RECONCILIATION_CAPABILITIES: tuple[str, ...] = (
    "target_reader",
    "reconciliation_store",
    "clock",
    "audit_appender",
)


@runtime_checkable
class ExecutionClock(Protocol):
    """Server-controlled time source: UTC for persistence, monotonic for waits."""

    def now_utc(self) -> datetime:
        """The authoritative UTC time for expiry and freshness decisions."""

    def monotonic_seconds(self) -> float:
        """A monotonic elapsed-time source for in-process deadlines."""


@runtime_checkable
class IdentityProvider(Protocol):
    """Trusted identity boundary; the coordinator never reads identity fields."""

    def provider_id(self) -> str:
        """Stable identifier of the provider implementation and profile."""

    def resolve_actor(self) -> ActorContext | None:
        """Return the trusted actor, or ``None`` when identity is unavailable."""


@runtime_checkable
class OperationDispatcher(Protocol):
    """Dispatch of one already-approved attempt. Never passed to reconciliation."""

    def dispatch(
        self,
        *,
        intent: OperationIntent,
        execution_id: str,
        attempt_id: str,
    ) -> DispatchResult:
        """Invoke the registered operation.

        The returned :class:`DispatchResult` is audit detail only: it is not
        evidence that target state changed and cannot produce SUCCEEDED.
        """


@runtime_checkable
class TargetReader(Protocol):
    """Read-only target observation capability, bound to exact target identity."""

    def read_target_state(self, target: OperationTarget) -> ObservedTargetState:
        """Read fresh target state; never a cached object or adapter result."""


@runtime_checkable
class Verifier(Protocol):
    """Independent verification of expected postconditions."""

    def strategy_id(self) -> str:
        """Registered verifier strategy identifier."""

    def strategy_version(self) -> int:
        """Registered verifier strategy version."""

    def verify(
        self,
        *,
        intent: OperationIntent,
        execution_id: str,
        attempt_id: str,
        reader: TargetReader,
    ) -> ExecutionVerification:
        """Read target state independently and classify the observations."""


@runtime_checkable
class AuditAppender(Protocol):
    """Append-only audit capability. No update or delete surface is exposed."""

    def append(self, event: AuditEvent) -> None:
        """Append one validated audit event."""


@runtime_checkable
class ReconciliationStore(Protocol):
    """Reconciliation-record access only.

    It cannot mutate the original execution outcome, create attempts, dispatch,
    or expose a generic store handle.
    """

    def get_reconciliation(
        self, reconciliation_id: str
    ) -> ExecutionReconciliation | None:
        """Load one reconciliation lifecycle record."""

    def get_execution_outcome(
        self, execution_id: str
    ) -> ExecutionOutcomeRecord | None:
        """Read the original immutable outcome; read-only by design."""

    def save_reconciliation(
        self, reconciliation: ExecutionReconciliation
    ) -> None:
        """Persist a reconciliation lifecycle phase or observation."""

    def save_resolution(self, resolution: ReconciliationResolutionRecord) -> None:
        """Persist a completed reconciliation resolution."""


class ReconciliationDependencies(ImmutableContract):
    """The complete, closed set of capability *references* reconciliation receives.

    ``extra="forbid"`` limits the declared reference set to the four permitted
    names. It does not inspect the concrete objects: a target reader that also
    implements ``OperationDispatcher`` still satisfies this container. See the
    module docstring on Protocols as shapes rather than sandboxes.
    """

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        frozen=True,
        arbitrary_types_allowed=True,
    )

    target_reader: TargetReader
    reconciliation_store: ReconciliationStore
    clock: ExecutionClock
    audit_appender: AuditAppender


__all__ = [
    "AuditAppender",
    "ExecutionClock",
    "IdentityProvider",
    "OperationDispatcher",
    "RECONCILIATION_CAPABILITIES",
    "ReconciliationDependencies",
    "ReconciliationStore",
    "TargetReader",
    "Verifier",
]
