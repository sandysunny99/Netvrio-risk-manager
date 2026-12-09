from dataclasses import dataclass, field
from enum import Enum
from typing import FrozenSet


class Role(str, Enum):
    """Roles granted by the identity provider. Each route names the roles it accepts."""

    ANALYST = "analyst"            # read operations data, resolve review decisions
    AUDITOR = "auditor"            # read audit ledger and verification only
    POLICY_ADMIN = "policy_admin"  # change policy (no policy-write routes exist yet)
    INGEST = "ingest"              # machine client posting signed payment events
    ADMIN = "admin"                # operator: demo controls, provider verification


ALL_ROLES: FrozenSet[Role] = frozenset(Role)


@dataclass(frozen=True)
class Principal:
    subject: str
    tenant_id: str
    roles: FrozenSet[Role] = field(default_factory=frozenset)
    auth_method: str = "jwt"  # "jwt" | "test_header" | "stream_ticket"

    def has_any(self, *roles: Role) -> bool:
        return bool(self.roles.intersection(roles))
