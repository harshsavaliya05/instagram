from fastapi import APIRouter, Depends, HTTPException, Path, Request
from sqlalchemy.orm import Session

from .. import models, schemas
from ..config import settings
from ..db import get_db
from ..deps import current_user, require_roles
from ..security import audit, client_ip, signed_media_url

router = APIRouter(prefix="/targets", tags=["targets"])
# Writes are super_admin-only. Managers and employees are view-only.
staff = require_roles("super_admin")
UsernamePath = Path(..., min_length=1, max_length=64, pattern=r"^[a-z0-9_.]+$")


def to_out(t: models.Target, monitor: str = "") -> schemas.TargetOut:
    return schemas.TargetOut(
        id=t.id,
        username=t.username,
        status=t.status,
        posts=t.posts,
        followers=t.followers,
        following=t.following,
        bio=t.bio,
        avatar_url=signed_media_url(t.avatar_url),
        monitor=monitor or t.monitor,
        last_check=t.last_check,
        last_activity=t.last_activity,
    )


def auto_assign_monitor(db: Session, target_id: int) -> str:
    existing = db.query(models.MonitorTarget).filter_by(target_id=target_id).first()
    if existing:
        m = db.query(models.Monitor).filter_by(id=existing.monitor_id).first()
        return m.name if m else ""

    monitors = (
        db.query(models.Monitor)
        .filter(models.Monitor.status.in_(["Live", "Unverified", "Expiring"]))
        .order_by(models.Monitor.name)
        .all()
    )
    if not monitors:
        monitors = db.query(models.Monitor).order_by(models.Monitor.name).all()
    if not monitors:
        return ""

    counts: list[tuple[int, models.Monitor]] = []
    for m in monitors:
        c = db.query(models.MonitorTarget).filter_by(monitor_id=m.id).count()
        counts.append((c, m))

    counts.sort(key=lambda x: (x[0], x[1].name))

    chosen: models.Monitor | None = None
    for c, m in counts:
        if c < 5:
            chosen = m
            break
    if not chosen and counts:
        chosen = counts[0][1]

    if chosen:
        link = models.MonitorTarget(monitor_id=chosen.id, target_id=target_id)
        db.add(link)
        t = db.query(models.Target).filter_by(id=target_id).first()
        if t:
            t.monitor = chosen.name
        db.commit()
        return chosen.name
    return ""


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
        else:
            mon = auto_assign_monitor(db, t.id)
        out.append(to_out(t, mon or t.monitor))
    return out


@router.post("", response_model=schemas.TargetOut, status_code=201)
def add_target(
    body: schemas.TargetCreate,
    request: Request,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    clean = body.username.strip().lower()
    if db.query(models.Target).filter_by(username=clean).first():
        raise HTTPException(409, "This username is already monitored.")
    if db.query(models.Target).count() >= settings.MAX_TARGETS:
        raise HTTPException(409, f"Target limit reached ({settings.MAX_TARGETS}).")
    t = models.Target(username=clean, last_activity="First check scheduled")
    db.add(t)
    db.flush()
    audit(db, me.username, "added target", target=clean, ip=client_ip(request))
    db.commit()
    db.refresh(t)
    mon = auto_assign_monitor(db, t.id)
    return to_out(t, mon)


@router.patch("/{username}", response_model=schemas.TargetOut)
def rename_target(
    body: schemas.TargetRename,
    request: Request,
    username: str = UsernamePath,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    t = db.query(models.Target).filter_by(username=username.lower()).first()
    if t is None:
        raise HTTPException(404, "Target not found.")
    if body.username != t.username and db.query(models.Target).filter_by(username=body.username).first():
        raise HTTPException(409, "This username is already monitored.")
    old = t.username
    t.username = body.username
    t.last_activity = "Renamed by admin"
    audit(db, me.username, "renamed target", target=f"{old} -> {body.username}", ip=client_ip(request))
    db.commit()
    db.refresh(t)
    return to_out(t)


@router.delete("/{username}")
def remove_target(
    request: Request,
    username: str = UsernamePath,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    t = db.query(models.Target).filter_by(username=username.lower()).first()
    if t is None:
        raise HTTPException(404, "Target not found.")
    db.query(models.MonitorTarget).filter_by(target_id=t.id).delete()
    audit(db, me.username, "removed target", target=t.username, ip=client_ip(request))
    db.delete(t)
    db.commit()
    return {"ok": True}
