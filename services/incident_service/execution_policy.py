"""Phase 0.28.1 policy-version semantics, as pure predicates.

No policy engine, no configuration, no I/O. Phase 0.28 requires *exact* equality
between the active policy version and the version approved into the proposal.
Any policy change requires a new proposal and a new approval; there is no
compatibility map in this phase.
"""

from __future__ import annotations

#: The only compatibility rule in Phase 0.28: exact equality.
POLICY_VERSION_COMPATIBILITY_RULE = "exact_equality"

#: What a mismatch requires. Deliberately not "re-evaluate"; a new proposal.
POLICY_VERSION_MISMATCH_REMEDY = "new_proposal_and_approval"

POLICY_VERSION_MISMATCH_CODE = "POLICY_VERSION_MISMATCH"


class PolicyVersionMismatch(ValueError):
    """The active policy version differs from the approved policy version."""

    reason_code = POLICY_VERSION_MISMATCH_CODE

    def __init__(self, approved: str, active: str) -> None:
        self.approved_policy_version = approved
        self.active_policy_version = active
        super().__init__(
            "policy version mismatch requires a new proposal and approval: "
            f"approved {approved!r} != active {active!r}"
        )


def _require_version(value: str, name: str) -> str:
    if not isinstance(value, str) or not value or not value.strip():
        raise ValueError(f"{name} must be a non-empty policy version string")
    return value


def policy_versions_compatible(
    *, approved_policy_version: str, active_policy_version: str
) -> bool:
    """Whether dispatch-time policy is the exact approved policy version."""
    approved = _require_version(
        approved_policy_version, "approved_policy_version"
    )
    active = _require_version(active_policy_version, "active_policy_version")
    return approved == active


def validate_policy_version_match(
    *, approved_policy_version: str, active_policy_version: str
) -> None:
    """Fail closed on any policy-version difference."""
    if not policy_versions_compatible(
        approved_policy_version=approved_policy_version,
        active_policy_version=active_policy_version,
    ):
        raise PolicyVersionMismatch(
            approved_policy_version, active_policy_version
        )


def policy_change_requires_reapproval(
    *, approved_policy_version: str, active_policy_version: str
) -> bool:
    """A material policy change always requires a fresh proposal and approval."""
    return not policy_versions_compatible(
        approved_policy_version=approved_policy_version,
        active_policy_version=active_policy_version,
    )


__all__ = [
    "POLICY_VERSION_COMPATIBILITY_RULE",
    "POLICY_VERSION_MISMATCH_CODE",
    "POLICY_VERSION_MISMATCH_REMEDY",
    "PolicyVersionMismatch",
    "policy_change_requires_reapproval",
    "policy_versions_compatible",
    "validate_policy_version_match",
]
