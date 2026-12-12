"""The operator guide has one configured owner and named, revocable readers."""
from __future__ import annotations

from functools import cache
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session, select

from impactweb.auth import Caller, as_utc, has_site_access, hash_password, is_user_account_active
from impactweb.models import RunbookGrant, UserAccount, utcnow
from impactweb.seed import DEMO_PASSWORD, DEMO_USERS

PRIVATE_OPERATOR_HEADERS = {
    "Cache-Control": "private, no-store, max-age=0",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
}


@cache
def _example_hashes() -> frozenset[str]:
    return frozenset(hash_password(p) for p in (DEMO_PASSWORD, "change-me-local-admin-password", ""))


class ReaderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)


def _eligible(user: UserAccount, mode: str, session: Session) -> bool:
    if user.is_service_account or not is_user_account_active(user):
        return False
    locked = as_utc(user.locked_until)
    if locked and locked > utcnow():
        return False
    if mode == "local" and (
        not user.password_hash or user.password_hash.startswith("!") or user.password_hash in _example_hashes()
    ):
        return False
    return has_site_access(session, user, mode)


def install_operator_access(
    app: FastAPI, api: APIRouter, *, owner: str, mode: str, jwt_secret: str, edge_secret: str,
    get_session, get_caller, log_activity, docs_dir: Path,
) -> None:
    # Local user issuers receive the passwords they create. Only the
    # pre-existing private facilitator can own the laptop guide.
    local_id, local_email = next((row[0], row[1]) for row in DEMO_USERS if row[0] == "usr-facilitator")
    key = jwt_secret if mode == "local" else edge_secret
    configured = ((mode == "exe" or (mode == "local" and owner == local_email))
                  and owner.count("@") == 1 and "," not in owner
                  and len(key.strip()) >= 32 and not key.startswith(("change-me-", "local-dev-", "tar-twin-local-dev-")))

    def get_grant(session: Session, user_id: str) -> RunbookGrant | None:
        return session.get(RunbookGrant, {"owner_email": owner, "auth_mode": mode, "user_id": user_id})

    def is_owner(user: UserAccount) -> bool:
        return user.email.strip().lower() == owner and (mode == "exe" or user.id == local_id)

    def current_reader(
        request: Request, session: Session = Depends(get_session), caller: Caller = Depends(get_caller),
    ) -> UserAccount:
        # Never inherit the open demo fallback or a delegated service token.
        if mode == "local" and not request.headers.get("authorization", "").startswith("Bearer "):
            raise HTTPException(401, "Sign in to continue")
        site = request.headers.get("sec-fetch-site", "")
        origin = request.headers.get("origin")
        if site not in ("", "none", "same-origin") or (
            origin and origin not in ("https://" + request.headers["host"], "http://" + request.headers["host"])
        ):
            raise HTTPException(403, "Use the operator page on this site")
        user = caller.user
        if (not configured or caller.kind != "user" or user is None or not _eligible(user, mode, session)):
            raise HTTPException(403, "Operator access required")
        if not is_owner(user):
            grant = get_grant(session, user.id)
            if grant is None or grant.email != user.email:
                raise HTTPException(403, "Operator access required")
        return user

    def owner_only(user: UserAccount = Depends(current_reader)) -> UserAccount:
        if not is_owner(user):
            raise HTTPException(403, "Only the operator owner may change access")
        return user

    @app.get("/operator", include_in_schema=False)
    def operator_entry():
        return FileResponse(Path(__file__).with_name("operator.html"), media_type="text/html")

    @app.get("/runbook.html", include_in_schema=False, dependencies=[Depends(current_reader)])
    def runbook():
        path = docs_dir / "runbook.html"
        if not path.is_file():
            raise HTTPException(404, "Operator guide unavailable")
        return FileResponse(path, media_type="text/html")

    @api.get("/api/v1/operator")
    def access(readers: bool = False, user: UserAccount = Depends(current_reader),
               session: Session = Depends(get_session)):
        result = {"email": user.email, "owner": is_owner(user)}
        if readers and result["owner"]:
            rows = session.exec(select(RunbookGrant).where(
                RunbookGrant.owner_email == owner, RunbookGrant.auth_mode == mode
            ).order_by(RunbookGrant.email))
            result["readers"] = [{"id": row.user_id, "email": row.email} for row in rows]
        return result

    @api.post("/api/v1/operator/grants")
    def grant_access(body: ReaderRequest, actor: UserAccount = Depends(owner_only),
                     session: Session = Depends(get_session)):
        email = body.email.strip().lower()
        target = session.exec(select(UserAccount).where(UserAccount.email == email)).first()
        if target is None or target.id == actor.id or not _eligible(target, mode, session):
            raise HTTPException(400, "Choose another active individual account with site access")
        if get_grant(session, target.id) is None:
            session.add(RunbookGrant(owner_email=owner, auth_mode=mode, user_id=target.id, email=target.email))
            log_activity(session, user_id=actor.id, email=actor.email, action="runbook_granted", detail=target.email)
            session.commit()
        return {"granted": True}

    @api.delete("/api/v1/operator/grants/{user_id}")
    def revoke_access(user_id: str, actor: UserAccount = Depends(owner_only),
                      session: Session = Depends(get_session)):
        grant = get_grant(session, user_id)
        if grant is not None:
            session.delete(grant)
            log_activity(session, user_id=actor.id, email=actor.email, action="runbook_revoked", detail=grant.email)
            session.commit()
        return {"granted": False}
