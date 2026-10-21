from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from . import models
from .db import get_db
from .security import read_token

bearer = HTTPBearer(auto_error=False)


def current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> models.User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Login required.")
    payload = read_token(creds.credentials)
    if not payload or "sub" not in payload:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired. Sign in again.")
    user = db.query(models.User).filter_by(username=payload["sub"]).first()
    if user is None or not user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account disabled.")
    # Password reset / forced sign-out bumps token_version, which invalidates
    # every JWT minted before it (stateless logout without a token table).
    if int(payload.get("ver", 0)) != int(user.token_version or 0):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired. Sign in again.")
    request.state.user = user
    return user


def require_roles(*roles: str):
    def guard(user: models.User = Depends(current_user)) -> models.User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed for this role.")
        return user

    return guard


def scraping_paused(db: Session) -> bool:
    """True while the admin has scraping stopped.

    One place for this on purpose: /sessions, /schedule/status and /dashboard
    all have to agree, and a page that says "paused" next to a live-looking
    counter is exactly the lie this app must never tell.
    """
    row = db.query(models.Setting).filter_by(key="scraping_paused").first()
    return row is not None and (row.value or "").lower() == "true"
