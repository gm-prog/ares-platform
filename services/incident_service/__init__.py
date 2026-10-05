"""Phase 0.24 operational telemetry and incident state service.

Small, dependency-light, and deliberately narrow: it records operational
observations and externally supplied alerts, and it holds incident state in a
local SQLite database. It performs no detection, no remediation, and no
autonomous action of any kind.
"""

__all__ = ["__version__"]

#: Service version, surfaced by the FastAPI application metadata.
__version__ = "0.24.0"
