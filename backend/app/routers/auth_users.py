from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from .. import models, schemas
from ..db import get_db
from ..deps import current_user, require_roles
from ..security import hash_password, make_token, throttle_hit, throttle_ok, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=schemas.TokenOut)
def login(body: schemas.LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    if not throttle_ok(ip):
        raise HTTPException(429, "Too many attempts. Try again in 10 minutes.")
    user = (
        db.query(models.User)
        .filter_by(username=body.username.strip().lower())
        .first()
    )
    if user is None or not user.active or not verify_password(body.password, user.password_hash):
        throttle_hit(ip)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password.")
    return schemas.TokenOut(
        access_token=make_token(user.username, user.role),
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
    _: models.User = Depends(super_only),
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
    db.commit()
    db.refresh(user)
    return schemas.UserOut(id=user.id, username=user.username, role=user.role, active=user.active)


@users_router.patch("/{username}/active")
def set_active(
    username: str,
    active: bool,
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
    db.commit()
    return {"ok": True}


@users_router.patch("/{username}/password")
def reset_password(
    username: str,
    body: schemas.PasswordReset,
    _: models.User = Depends(super_only),
    db: Session = Depends(get_db),
):
    user = db.query(models.User).filter_by(username=username.lower()).first()
    if user is None:
        raise HTTPException(404, "Member not found.")
    user.password_hash = hash_password(body.password)
    db.commit()
    return {"ok": True}


@users_router.delete("/{username}")
def delete_user(
    username: str,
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
    db.delete(user)
    db.commit()
    return {"ok": True}
