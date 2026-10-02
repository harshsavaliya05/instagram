from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..db import get_db
from ..deps import current_user, require_roles

router = APIRouter(prefix="/targets", tags=["targets"])
# Writes are super_admin-only. Managers and employees are view-only.
staff = require_roles("super_admin")


def to_out(t: models.Target, monitor: str = "") -> schemas.TargetOut:
    return schemas.TargetOut(
        id=t.id,
        username=t.username,
        status=t.status,
        posts=t.posts,
        followers=t.followers,
        following=t.following,
        bio=t.bio,
        avatar_url=t.avatar_url,
        monitor=monitor or t.monitor,
        last_check=t.last_check,
        last_activity=t.last_activity,
    )


@router.get("", response_model=list[schemas.TargetOut])
def list_targets(_: models.User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(models.Target).order_by(models.Target.username).all()
    out = []
    for t in rows:
        link = (
            db.query(models.MonitorTarget)
            .filter_by(target_id=t.id)
            .first()
        )
        mon = ""
        if link:
            m = db.query(models.Monitor).filter_by(id=link.monitor_id).first()
            mon = m.name if m else ""
        out.append(to_out(t, mon or t.monitor))
    return out


@router.post("", response_model=schemas.TargetOut, status_code=201)
def add_target(
    body: schemas.TargetCreate,
    _: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    if db.query(models.Target).filter_by(username=body.username).first():
        raise HTTPException(409, "This username is already monitored.")
    t = models.Target(username=body.username, last_activity="First check scheduled")
    db.add(t)
    db.commit()
    db.refresh(t)
    return to_out(t)


@router.patch("/{username}", response_model=schemas.TargetOut)
def rename_target(
    username: str,
    body: schemas.TargetRename,
    _: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    t = db.query(models.Target).filter_by(username=username.lower()).first()
    if t is None:
        raise HTTPException(404, "Target not found.")
    if body.username != t.username and db.query(models.Target).filter_by(username=body.username).first():
        raise HTTPException(409, "This username is already monitored.")
    t.username = body.username
    t.last_activity = "Renamed by admin"
    db.commit()
    db.refresh(t)
    return to_out(t)


@router.delete("/{username}")
def remove_target(
    username: str,
    _: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    t = db.query(models.Target).filter_by(username=username.lower()).first()
    if t is None:
        raise HTTPException(404, "Target not found.")
    db.query(models.MonitorTarget).filter_by(target_id=t.id).delete()
    db.delete(t)
    db.commit()
    return {"ok": True}
