"""Phase 0.28.1 typed operation contract and registry-entry shape.

This module defines what a registered operation must declare. It deliberately
contains **no executable registration**: :data:`REGISTERED_OPERATIONS` is empty,
no adapter or handler is imported, no dynamic loading exists, and an entry can
never be marked enabled in this milestone. The simulated operation is declared
as a parameter schema only; its adapter and verifier belong to later milestones.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictInt, model_validator

from .execution_contracts import (
    PHASE_028_MINIMUM_MATERIAL_FIELDS,
    CapabilityName,
    Environment,
    ExpectedPostcondition,
    Identifier,
    ImmutableContract,
    MarkerValue,
    MaterialIncidentField,
    OperationId,
    OperationPrecondition,
    PolicyVersion,
)

#: Parameter schema version for the single declared Phase 0.28 operation.
SIMULATED_SET_MARKER_PARAMETER_SCHEMA_VERSION = 1

#: The exact bounded parameter the simulated operation will accept.
SIMULATED_SET_MARKER_V1_PARAMETERS: tuple[str, ...] = ("marker_value",)

#: Phase 0.28.1 registers nothing executable. Later milestones replace this
#: empty tuple with immutable code-defined entries, never dynamic imports.

#: No execution path may be enabled while this is false.
REGISTRY_EXECUTION_ENABLED = False

#: Capabilities a dispatchable simulated operation must declare.
REQUIRED_OPERATION_CAPABILITIES: tuple[str, ...] = (
    "operation_dispatcher",
    "target_reader",
    "verifier",
    "audit_appender",
)


class SimulatedSetMarkerParameters(ImmutableContract):
    """Declared typed parameters for ``simulated.set_marker`` v1.

    A bounded marker string only: no URLs, resource identifiers, command text,
    scripts, or free-form parameter maps.
    """

    parameters_schema_version: Literal[1] = (
        SIMULATED_SET_MARKER_PARAMETER_SCHEMA_VERSION
    )
    marker_value: MarkerValue


class OperationRegistryEntry(ImmutableContract):
    """The complete declaration of one registered operation version.

    There is intentionally no adapter, handler, callable, import path, or target
    URL field. ``enabled`` is fixed to ``False`` in Phase 0.28.1, so even a
    future entry cannot be turned into an execution path by configuration here.

    ``allowed_environments`` is an enforced Phase 0.28 invariant, not a
    convention: every entry must declare exactly the ``simulation`` environment
    with no duplicates, so a registry entry can never describe staging or
    production capability.
    """

    operation_id: OperationId
    operation_version: StrictInt = Field(ge=1, le=1000)
    parameters_schema_version: Literal[1]
    required_parameters: tuple[Identifier, ...] = Field(min_length=1, max_length=32)
    target_type: Identifier
    allowed_environments: tuple[Environment, ...] = Field(
        min_length=1, max_length=3
    )
    preconditions: tuple[OperationPrecondition, ...] = Field(
        min_length=1, max_length=16
    )
    expected_postconditions: tuple[ExpectedPostcondition, ...] = Field(
        min_length=1, max_length=16
    )
    verifier_strategy_id: Identifier
    verifier_strategy_version: StrictInt = Field(ge=1, le=1000)
    policy_version: PolicyVersion
    execution_profile: Literal["simulation_only"] = "simulation_only"
    max_attempts: Literal[1] = 1
    dispatch_timeout_ms: StrictInt = Field(ge=1, le=30_000)
    verification_timeout_ms: StrictInt = Field(ge=1, le=60_000)
    material_incident_fields: tuple[MaterialIncidentField, ...] = Field(
        min_length=1, max_length=16
    )
    required_capabilities: tuple[CapabilityName, ...] = Field(
        min_length=1, max_length=6
    )
    enabled: Literal[False] = False

    @model_validator(mode="after")
    def _validate_phase_scope(self) -> OperationRegistryEntry:
        declared = set(self.material_incident_fields)
        missing = PHASE_028_MINIMUM_MATERIAL_FIELDS - declared
        if missing:
            raise ValueError(
                "entry must declare every material incident field: "
                + ", ".join(sorted(missing))
            )
        capabilities = set(self.required_capabilities)
        missing_capabilities = set(REQUIRED_OPERATION_CAPABILITIES) - capabilities
        if missing_capabilities:
            raise ValueError(
                "entry must require the declared capabilities: "
                + ", ".join(sorted(missing_capabilities))
            )
        # Enforced Phase 0.28 invariant: simulation-only environments, no
        # staging/production and no duplicate declarations.
        if len(set(self.allowed_environments)) != len(self.allowed_environments):
            raise ValueError(
                "registry entry allowed_environments must not repeat a value"
            )
        for environment in self.allowed_environments:
            if environment != "simulation":
                raise ValueError(
                    "registry entry allowed_environments must contain only "
                    f"'simulation', not {environment!r}"
                )
        return self


#: Phase 0.28.1 registers nothing executable. Later milestones replace this
#: empty tuple with immutable code-defined entries, never dynamic imports.
REGISTERED_OPERATIONS: tuple[OperationRegistryEntry, ...] = ()


__all__ = [
    "OperationRegistryEntry",
    "REGISTERED_OPERATIONS",
    "REGISTRY_EXECUTION_ENABLED",
    "REQUIRED_OPERATION_CAPABILITIES",
    "SIMULATED_SET_MARKER_PARAMETER_SCHEMA_VERSION",
    "SIMULATED_SET_MARKER_V1_PARAMETERS",
    "SimulatedSetMarkerParameters",
]
