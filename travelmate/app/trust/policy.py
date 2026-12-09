"""Authorization in one place: authorize(subject, action, resource) -> Decision.

Four models, one engine:
- PBAC: the rules are data (policies.json), not if-statements spread over the routes.
- RBAC: a rule may need a role (user, admin, operator).
- ABAC: a rule may test attributes (account locked, trip ended, number of shares).
- ReBAC: a rule may test the subject's relation to the resource (owner, shared editor/viewer).
A deny wins over any allow, and nothing matching means deny. Every denial is logged with the rule.
"""

# Phân quyền tập trung: mọi câu hỏi "ai được làm gì trên cái gì" đi qua authorize(). Quy tắc nằm trong
# policies.json (PBAC); điều kiện theo vai trò (RBAC), thuộc tính (ABAC) và quan hệ (ReBAC) viết ở CONDITIONS.

import json
import logging
from dataclasses import dataclass, field
from datetime import date
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException

logger = logging.getLogger(__name__)

POLICY_FILE = Path(__file__).with_name("policies.json")
MAX_SHARES = 10
EFFECTS = {"allow", "deny"}


@dataclass(frozen=True)
class Subject:
    """Who asks: a signed-in user, the operator token, or an anonymous visitor."""

    id: str | None = None
    role: str = "anonymous"  # user | admin | operator | anonymous
    status: str = "active"

    @classmethod
    def of(cls, user):
        """From a user dict (store.public_user); None is an anonymous visitor."""
        if user is None:
            return cls()
        return cls(id=user["id"], role=user["role"], status=user.get("status", "active"))


OPERATOR = Subject(id="operator", role="operator")


@dataclass(frozen=True)
class Resource:
    """What is acted on. Attributes carry what conditions test (owner_id, shares, end_date...)."""

    type: str
    attrs: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    policy: str | None  # the rule that decided; None when nothing matched (default deny)
    reason: str


def share_role(subject, resource):
    return (resource.attrs.get("shares") or {}).get(subject.id)


# Điều kiện có tên, dùng trong mục "when" của policies.json.
CONDITIONS = {
    # RBAC
    "role:admin": lambda s, r: s.role == "admin",
    "role:operator": lambda s, r: s.role == "operator",
    "role:user": lambda s, r: s.role == "user",
    # ABAC
    "account_locked": lambda s, r: s.status == "locked",
    "trip_ended": lambda s, r: bool(r.attrs.get("end_date")) and date.fromisoformat(r.attrs["end_date"]) < date.today(),
    "shares_full": lambda s, r: len(r.attrs.get("shares") or {}) >= MAX_SHARES,
    # ReBAC
    "owner": lambda s, r: s.id is not None and s.id == r.attrs.get("owner_id"),
    "not_owner": lambda s, r: s.id is None or s.id != r.attrs.get("owner_id"),
    "shared:editor": lambda s, r: s.id is not None and share_role(s, r) == "editor",
    "shared:viewer": lambda s, r: s.id is not None and share_role(s, r) == "viewer",
}


@lru_cache(maxsize=4)
def load_policies(path=POLICY_FILE):
    """The rules, checked once: a typo in the file must stop the app, not silently allow or deny."""
    rules = json.loads(Path(path).read_text(encoding="utf-8"))["policies"]
    seen = set()
    for rule in rules:
        unknown = [c for c in rule.get("when", []) if c not in CONDITIONS]
        if rule["id"] in seen or rule["effect"] not in EFFECTS or not rule["actions"] or unknown:
            raise ValueError(f"Invalid policy {rule['id']}: unknown conditions {unknown}")
        seen.add(rule["id"])
    return tuple(rules)


def matches(rule, subject, action, resource):
    if rule.get("resource") not in (None, resource.type):
        return False
    if not any(fnmatchcase(action, pattern) for pattern in rule["actions"]):
        return False
    return all(CONDITIONS[name](subject, resource) for name in rule.get("when", []))


def authorize(subject, action, resource=None, policies=None):
    """Decide one request. Deny overrides allow; no matching rule is a deny."""
    resource = resource or Resource("app")
    hits = [rule for rule in (policies or load_policies()) if matches(rule, subject, action, resource)]
    deny = next((rule for rule in hits if rule["effect"] == "deny"), None)
    if deny:
        decision = Decision(False, deny["id"], deny.get("why", ""))
    elif hits:
        return Decision(True, hits[0]["id"], hits[0].get("why", ""))
    else:
        decision = Decision(False, None, "No rule allows this.")
    logger.info("authz outcome=deny action=%s resource=%s role=%s policy=%s", action, resource.type, subject.role,
                decision.policy)
    return decision


def require(subject, action, resource=None, hide=False, message=None):
    """authorize() for a route: 403 when denied; 404 with hide=True so others cannot tell the thing exists."""
    decision = authorize(subject, action, resource)
    if not decision.allowed:
        raise HTTPException(404 if hide else 403,
                            message or ("Không tìm thấy." if hide else "Bạn không có quyền làm việc này."))
    return decision
