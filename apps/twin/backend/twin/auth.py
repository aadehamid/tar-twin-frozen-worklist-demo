"""Authentication and exercise-membership verification for the Digital Twin API (AUTH_MODE=local | exe)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request, status

from twin.ai_access import live_ai_access as live_ai_access
from twin.clients import ImpactWebClient

# Fallback demo membership directory used ONLY when Twin runs standalone without an IMPACT Web client.
STANDALONE_DEMO_USERS: dict[str, dict[str, Any]] = {
    "usr-facilitator": {"id": "usr-facilitator", "email": "facilitator@demo.local", "full_name": "A. Facilitator", "role": "facilitator"},
    "usr-ta-manager": {"id": "usr-ta-manager", "email": "ta.manager@demo.local", "full_name": "M. Turnaround", "role": "ta_manager"},
    "usr-planner": {"id": "usr-planner", "email": "j.planner@demo.local", "full_name": "J. Planner", "role": "planner"},
    "usr-fixed": {"id": "usr-fixed", "email": "fixed.lead@demo.local", "full_name": "R. Fixed-Equip", "role": "source_group"},
    "usr-rotating": {"id": "usr-rotating", "email": "rotating.lead@demo.local", "full_name": "S. Rotating", "role": "source_group"},
    "usr-drb": {"id": "usr-drb", "email": "drb.member@demo.local", "full_name": "P. Review-Board", "role": "drb_member"},
    "usr-viewer": {"id": "usr-viewer", "email": "viewer@demo.local", "full_name": "V. Observer", "role": "viewer"},
}


def decode_jwt(token: str, secret: str) -> dict[str, Any] | None:
    if not secret:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    header, payload, sig = parts
    expected = base64.urlsafe_b64encode(
        hmac.new(secret.encode("utf-8"), f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest()
    ).decode().rstrip("=")
    if not hmac.compare_digest(sig, expected):
        return None
    pad = "=" * (-len(payload) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + pad).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict) or int(data.get("exp", 0)) < int(time.time()):
        return None
    return data


TWIN_ACT_AS_ROLES: frozenset[str] = frozenset({"admin_all", "ta_manager", "planner", "source_group", "drb_member", "viewer"})


@dataclass(frozen=True)
class AuthenticatedMember:
    user_id: str
    email: str
    full_name: str
    role: str
    exercise_id: str
    is_admin: bool = False
    act_as_role: str | None = None

    @property
    def effective_role(self) -> str:
        if self.is_admin and self.act_as_role:
            return self.act_as_role
        return self.role


def _with_admin_act_as(
    request: Request,
    member: AuthenticatedMember,
    *,
    is_global_admin: bool,
) -> AuthenticatedMember:
    """Apply X-Act-As-Role ONLY when IMPACT Web explicitly verifies the user as a global admin.

    Per-exercise persisted facilitator memberships (is_global_admin=False) cannot claim acting-as roles.
    """
    if not is_global_admin:
        return member
    raw = request.headers.get("X-Act-As-Role", "").strip().lower()
    act = raw if raw in TWIN_ACT_AS_ROLES else None
    return AuthenticatedMember(
        user_id=member.user_id,
        email=member.email,
        full_name=member.full_name,
        role=member.role,
        exercise_id=member.exercise_id,
        is_admin=True,
        act_as_role=act,
    )


def resolve_authenticated_member(
    request: Request,
    *,
    exercise_id: str,
    auth_mode: str,
    jwt_secret: str,
    edge_auth_secret: str,
    impactweb_client: ImpactWebClient | None,
    demo_open_access: bool = False,
) -> AuthenticatedMember:
    """Authenticate caller and resolve exercise membership strictly bound to verified principal identity."""
    if auth_mode == "local":
        auth_hdr = request.headers.get("Authorization", "")
        if not auth_hdr.startswith("Bearer "):
            if demo_open_access:
                guest_email = "j.planner@demo.local"
                if impactweb_client is not None:
                    try:
                        mems = impactweb_client.list_memberships(exercise_id)
                    except Exception as exc:
                        raise HTTPException(status_code=502, detail=f"Membership lookup failed: {exc}") from exc
                    for m in mems:
                        if str(m.get("email", "")).strip().lower() == guest_email:
                            return AuthenticatedMember(
                                user_id=str(m.get("user_id", "usr-planner")),
                                email=guest_email,
                                full_name=str(m.get("full_name") or "J. Planner"),
                                role=str(m.get("role", "planner")),
                                exercise_id=exercise_id,
                                is_admin=False,
                                act_as_role=None,
                            )
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Demo guest is not an active member of exercise {exercise_id}",
                    )
                if exercise_id != "EX-DEMO":
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Demo guest is not a member of exercise {exercise_id}",
                    )
                return AuthenticatedMember(
                    user_id="usr-planner",
                    email=guest_email,
                    full_name="J. Planner",
                    role="planner",
                    exercise_id=exercise_id,
                    is_admin=False,
                    act_as_role=None,
                )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
        token = auth_hdr[len("Bearer ") :].strip()

        # When IMPACT Web is wired and no separate local JWT secret override is required, delegate token
        # validation to IMPACT Web /api/v1/auth/me so IMPACT Web remains the single identity authority.
        if impactweb_client is not None and not jwt_secret:
            profile = impactweb_client.verify_user_token(token)
            if profile is None:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
            uid = str(profile.get("id", ""))
            email = str(profile.get("email", "")).strip().lower()
            full_name = str(profile.get("full_name") or email)
            for m in profile.get("memberships", []):
                if str(m.get("exercise_id")) == exercise_id:
                    return _with_admin_act_as(
                        request,
                        AuthenticatedMember(
                            user_id=uid,
                            email=email,
                            full_name=full_name,
                            role=str(m.get("role", "viewer")),
                            exercise_id=exercise_id,
                        ),
                        is_global_admin=bool(profile.get("is_admin")),
                    )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Not a member of exercise {exercise_id}")

        # Explicit JWT secret path: fail closed if secret is unset
        claims = decode_jwt(token, jwt_secret)
        if not claims or not claims.get("sub"):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
        user_id = str(claims["sub"])
        claim_email = str(claims.get("email", "")).strip().lower()

        if impactweb_client is not None:
            try:
                mems = impactweb_client.list_memberships(exercise_id)
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Membership lookup failed: {exc}") from exc
            for m in mems:
                if str(m.get("user_id", "")) == user_id:
                    m_email = str(m.get("email", "")).strip().lower()
                    if claim_email and m_email and claim_email != m_email:
                        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token subject/email mismatch")
                    return _with_admin_act_as(
                        request,
                        AuthenticatedMember(
                            user_id=user_id,
                            email=m_email,
                            full_name=str(m.get("full_name") or m_email),
                            role=str(m.get("role", "viewer")),
                            exercise_id=exercise_id,
                        ),
                        is_global_admin=bool(m.get("is_global_admin") or m.get("managed_by_allowlist")),
                    )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Not a member of exercise {exercise_id}")

        row = STANDALONE_DEMO_USERS.get(user_id)
        if row is None or exercise_id != "EX-DEMO":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Not a member of exercise {exercise_id}")
        if claim_email and claim_email != row["email"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token subject/email mismatch")
        return _with_admin_act_as(
            request,
            AuthenticatedMember(
                user_id=row["id"],
                email=row["email"],
                full_name=row["full_name"],
                role=row["role"],
                exercise_id=exercise_id,
            ),
            is_global_admin=(row["id"] == "usr-facilitator"),
        )

    if auth_mode == "exe":
        edge_secret = request.headers.get("X-Edge-Auth", "")
        email = request.headers.get("X-ExeDev-Email", "").strip().lower()
        if not edge_secret or not edge_auth_secret or not hmac.compare_digest(edge_secret, edge_auth_secret):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid edge auth header")
        if not email:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing X-ExeDev-Email header")
        if impactweb_client is not None:
            try:
                mems = impactweb_client.list_memberships(exercise_id)
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Membership lookup failed: {exc}") from exc
            for m in mems:
                if str(m.get("email", "")).strip().lower() == email:
                    return _with_admin_act_as(
                        request,
                        AuthenticatedMember(
                            user_id=str(m.get("user_id", "")),
                            email=email,
                            full_name=str(m.get("full_name") or email),
                            role=str(m.get("role", "viewer")),
                            exercise_id=exercise_id,
                        ),
                        is_global_admin=bool(m.get("is_global_admin") or m.get("managed_by_allowlist")),
                    )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Not a member of exercise {exercise_id}")
        for row in STANDALONE_DEMO_USERS.values():
            if row["email"] == email and exercise_id == "EX-DEMO":
                return _with_admin_act_as(
                    request,
                    AuthenticatedMember(
                        user_id=row["id"],
                        email=row["email"],
                        full_name=row["full_name"],
                        role=row["role"],
                        exercise_id=exercise_id,
                    ),
                    is_global_admin=(row["id"] == "usr-facilitator"),
                )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Not a member of exercise {exercise_id}")

    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unsupported auth mode")
