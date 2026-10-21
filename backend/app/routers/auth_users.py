from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from .. import models, schemas
from ..db import get_db
from ..deps import current_user, require_roles
from ..login_guard import (
    ip_failed,
    ip_login_status,
    login_cancel,
    login_failed,
    login_start,
    login_succeeded,
)
from ..security import (
    audit,
    burn_password_check,
    client_ip,
    hash_password,
    ip_key,
    login_security_key_ok,
    login_security_key_required,
    make_token,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _raise_login_failure(
    db: Session,
    ip: str,
    username_wait: int,
    left: int,
    message: str,
) -> None:
    """Record the failed attempt on both layers and raise the right response.

    Order matters: the IP layer can be a 15-minute 429 (with countdown) or a
    24-hour 403 block. Otherwise the username layer returns its 60-second 429.
    """
    ip_wait, ip_blocked = ip_failed(db, ip)
    if ip_blocked:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Too many failed logins from this network. Access is blocked for now.",
        )
    if ip_wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed logins from this network. Try again in {ip_wait} seconds.",
            headers={"Retry-After": str(ip_wait)},
        )
    if username_wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many wrong attempts. Try again in {username_wait} seconds.",
            headers={"Retry-After": str(username_wait)},
        )
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, message)


@router.post("/login", response_model=schemas.TokenOut)
def login(body: schemas.LoginIn, request: Request, db: Session = Depends(get_db)):
    username = body.username.strip().lower()[:64]
    ip = ip_key(client_ip(request))

    # IP layer: 25 failures / 15 min -> 15-min lock; three lockouts in 24 h
    # -> 24-hour network block. It is deliberately looser than the username
    # lock so a shared office is not locked by one person's typos.
    ip_wait, ip_blocked = ip_login_status(db, ip)
    if ip_blocked:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Too many failed logins from this network. Access is blocked for now.",
        )
    if ip_wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed logins from this network. Try again in {ip_wait} seconds.",
            headers={"Retry-After": str(ip_wait)},
        )

    # Username key is global (not tied to IP/device): 3 wrong attempts lock
    # that account for 60 seconds even from another device. Do NOT put the IP
    # in this key: that would turn one person's typos into an office-wide lock.
    keys = (f"login-user:{username}",)
    wait, _left = login_start(db, keys)
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many wrong attempts. Try again in {wait} seconds.",
            headers={"Retry-After": str(wait)},
        )

    user = db.query(models.User).filter_by(username=username).first()
    if user is None:
        # Same work as a real wrong-password check, so response timing does not
        # tell an attacker whether the username exists.
        burn_password_check(body.password)
        username_wait, left = login_failed(db, keys)
        _raise_login_failure(
            db,
            ip,
            username_wait,
            left,
            f"Wrong username or password. {left} "
            f"{'attempt' if left == 1 else 'attempts'} left.",
        )

    valid = verify_password(body.password, user.password_hash)
    if not user.active or not valid:
        username_wait, left = login_failed(db, keys)
        if user.active:
            message = (
                f"Wrong password. {left} "
                f"{'attempt' if left == 1 else 'attempts'} left."
            )
        else:
            message = (
                f"Wrong username or password. {left} "
                f"{'attempt' if left == 1 else 'attempts'} left."
            )
        _raise_login_failure(db, ip, username_wait, left, message)

    # Optional second step. This is a shared server-side secret, not a real
    # MFA factor. Do not reveal it to the frontend or count a missing key as a
    # password failure (the password was correct). A wrong key is a failed
    # login attempt and is rate-limited with the same username/IP counters.
    if login_security_key_required():
        if not body.security_key:
            login_cancel(db, keys)
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Password accepted. Enter your security key.",
                headers={"X-Security-Key-Required": "1"},
            )
        if not login_security_key_ok(body.security_key):
            username_wait, left = login_failed(db, keys)
            _raise_login_failure(
                db,
                ip,
                username_wait,
                left,
                f"Wrong security key. {left} "
                f"{'attempt' if left == 1 else 'attempts'} left.",
            )

    login_succeeded(db, keys)
    return schemas.TokenOut(
        access_token=make_token(user.username, user.role, user.token_version or 0),
        username=user.username,
        role=user.role,  # type: ignore[arg-type]
    )


@router.get("/me", response_model=schemas.UserOut)
def me(user: models.User = Depends(current_user)):
    return schemas.UserOut(id=user.id, username=user.username, role=user.role, active=user.active)  # type: ignore[arg-type]


users_router = APIRouter(prefix="/users", tags=["users"])
super_only = require_roles("super_admin")


def _active_super_count(db: Session) -> int:
    return db.query(models.User).filter_by(role="super_admin", active=True).count()


@users_router.get("", response_model=list[schemas.UserOut])
def list_users(_: models.User = Depends(super_only), db: Session = Depends(get_db)):
    rows = db.query(models.User).order_by(models.User.id).all()
    return [schemas.UserOut(id=u.id, username=u.username, role=u.role, active=u.active) for u in rows]


@users_router.post("", response_model=schemas.UserOut, status_code=201)
def create_user(
    body: schemas.UserCreate,
    request: Request,
    me: models.User = Depends(super_only),
    db: Session = Depends(get_db),
):
    if db.query(models.User).filter_by(username=body.username).first():
        raise HTTPException(409, "This username already exists.")
    user = models.User(
        username=body.username,
        password_hash=hash_password(body.password),
        role=body.role,
        active=True,
    )
    db.add(user)
    audit(db, me.username, "created team member", target=user.username, detail=user.role, ip=client_ip(request))
    db.commit()
    db.refresh(user)
    return schemas.UserOut(id=user.id, username=user.username, role=user.role, active=user.active)


@users_router.patch("/{username}/active")
def set_active(
    username: str,
    active: bool,
    request: Request,
    me: models.User = Depends(super_only),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter_by(username=username.lower()).first()
    if user is None:
        raise HTTPException(404, "Member not found.")
    if user.username == me.username and not active:
        raise HTTPException(400, "You cannot disable your own account.")
    if (
        user.role == "super_admin"
        and user.active
        and not active
        and _active_super_count(db) <= 1
    ):
        raise HTTPException(409, "The last super admin cannot be disabled.")
    user.active = active
    audit(
        db, me.username, "enabled member" if active else "disabled member",
        target=user.username, ip=client_ip(request),
    )
    db.commit()
    return {"ok": True}


@users_router.patch("/{username}/password")
def reset_password(
    username: str,
    body: schemas.PasswordReset,
    request: Request,
    me: models.User = Depends(super_only),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter_by(username=username.lower()).first()
    if user is None:
        raise HTTPException(404, "Member not found.")
    user.password_hash = hash_password(body.password)
    user.token_version = int(user.token_version or 0) + 1  # revoke old sessions
    audit(db, me.username, "reset password for", target=user.username, ip=client_ip(request))
    db.commit()
    return {"ok": True}


@users_router.delete("/{username}")
def delete_user(
    username: str,
    request: Request,
    me: models.User = Depends(super_only),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter_by(username=username.lower()).first()
    if user is None:
        raise HTTPException(404, "Member not found.")
    if user.username == me.username:
        raise HTTPException(400, "You cannot delete your own account.")
    if user.role == "super_admin" and user.active and _active_super_count(db) <= 1:
        raise HTTPException(409, "The last super admin cannot be deleted.")
    removed = user.username
    db.delete(user)
    audit(db, me.username, "deleted team member", target=removed, ip=client_ip(request))
    db.commit()
    return {"ok": True}
