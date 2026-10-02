from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..db import get_db
from ..deps import current_user, require_roles

router = APIRouter(prefix="/sessions", tags=["sessions"])
# Writes are super_admin-only. Managers and employees are view-only.
staff = require_roles("super_admin")


def targets_of(db: Session, monitor_id: int) -> list[str]:
    links = db.query(models.MonitorTarget).filter_by(monitor_id=monitor_id).all()
    names = []
    for link in links:
        t = db.query(models.Target).filter_by(id=link.target_id).first()
        if t:
            names.append(t.username)
    return sorted(names)


@router.get("", response_model=list[schemas.MonitorOut])
def list_sessions(_: models.User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(models.Monitor).order_by(models.Monitor.name).all()
    return [
        schemas.MonitorOut(
            id=m.id, name=m.name, login_user=m.login_user,
            status=m.status, last_check=m.last_check, targets=targets_of(db, m.id),
        )
        for m in rows
    ]


@router.post("", response_model=schemas.MonitorOut, status_code=201)
def add_session(
    body: schemas.MonitorCreate,
    _: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    if db.query(models.Monitor).filter_by(name=body.name.strip()).first():
        raise HTTPException(409, "This session name already exists.")
    m = models.Monitor(
        name=body.name.strip(), login_user=body.login_user.strip(), status="Unverified",
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    # NOTE: login_pass is verified on first scheduled check, never stored.
    return schemas.MonitorOut(
        id=m.id, name=m.name, login_user=m.login_user,
        status=m.status, last_check=m.last_check, targets=[],
    )


@router.patch("/{name}/replace")
def replace_session(
    name: str,
    body: schemas.MonitorCreate,
    _: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    m = db.query(models.Monitor).filter_by(name=name).first()
    if m is None:
        raise HTTPException(404, "Session not found.")
    m.login_user = body.login_user.strip()
    m.status = "Unverified"
    m.last_check = "never checked"
    db.commit()
    return {"ok": True, "status": "Unverified"}
