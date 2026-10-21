from fastapi import APIRouter, Depends, HTTPException, Path, Request
from sqlalchemy.orm import Session

from .. import models, schemas
from ..db import get_db
from ..deps import current_user, require_roles
from ..security import audit, client_ip, signed_media_url

router = APIRouter(prefix="/sessions", tags=["sessions"])
# Writes are super_admin-only. Managers and employees are view-only.
staff = require_roles("super_admin")
MonitorPath = Path(..., min_length=1, max_length=64, pattern=r"^[A-Za-z0-9 _.-]+$")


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
    from ..scraper.browser import has_valid_session

    rows = db.query(models.Monitor).order_by(models.Monitor.name).all()
    paused_row = db.query(models.Setting).filter_by(key="scraping_paused").first()
    paused = paused_row is not None and (paused_row.value or "").lower() == "true"
    out = []
    for m in rows:
        # Never claim Live/Expiring without a local session to back it:
        # no session file (or no sessionid cookie) definitely means the
        # monitor is NOT logged in, whatever the stored status says.
        status = m.status
        if status in ("Live", "Expiring") and not has_valid_session(m.name):
            status = "Unverified"
        # Paused scheduler means nothing is being watched right now, even
        # with a healthy login. Display-only: the stored status is untouched
        # so resume restores Live automatically.
        if paused and status in ("Live", "Expiring"):
            status = "Paused"
        out.append(schemas.MonitorOut(
            id=m.id, name=m.name, login_user=m.login_user,
            status=status, last_check=m.last_check, targets=targets_of(db, m.id),
        ))
    return out


@router.post("", response_model=schemas.MonitorOut, status_code=201)
def add_session(
    body: schemas.MonitorCreate,
    request: Request,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    if db.query(models.Monitor).filter_by(name=body.name.strip()).first():
        raise HTTPException(409, "This session name already exists.")
    m = models.Monitor(
        name=body.name.strip(), login_user=body.login_user.strip(), status="Unverified",
    )
    db.add(m)
    audit(db, me.username, "created monitor session", target=m.name, ip=client_ip(request))
    db.commit()
    db.refresh(m)
    # NOTE: login_pass is verified on first scheduled check, never stored.
    return schemas.MonitorOut(
        id=m.id, name=m.name, login_user=m.login_user,
        status=m.status, last_check=m.last_check, targets=[],
    )


@router.patch("/{name}/replace")
def replace_session(
    body: schemas.MonitorCreate,
    request: Request,
    name: str = MonitorPath,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    m = db.query(models.Monitor).filter_by(name=name).first()
    if m is None:
        raise HTTPException(404, "Session not found.")
    m.login_user = body.login_user.strip()
    m.status = "Unverified"
    m.last_check = "never checked"
    audit(db, me.username, "replaced monitor session", target=m.name, ip=client_ip(request))
    db.commit()
    return {"ok": True, "status": "Unverified"}


@router.post("/{name}/weblogin")
def weblogin(
    body: schemas.WebLoginIn,
    request: Request,
    name: str = MonitorPath,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    """Log a monitor into Instagram from the website. Password is used
    once inside the server and never stored. Super-admin only, throttled
    per IP so it cannot be used for password guessing."""
    from ..scraper import checker, weblogin as WL
    from ..security import throttle_hit, throttle_ok

    m = db.query(models.Monitor).filter_by(name=name).first()
    if m is None:
        raise HTTPException(404, "Session not found.")
    ip = client_ip(request)
    key = f"weblogin:{ip}"
    if not throttle_ok(key):
        raise HTTPException(429, "Too many login attempts. Wait 10 minutes.")
    username = body.login_user.strip()
    if not username:
        raise HTTPException(422, "Login username is required.")
    code = (body.code or "").strip() or None
    result = WL.login(name, username, body.login_pass, code, body.choice)
    try:
        del body.login_pass
    except Exception:
        pass
    if not result.get("ok") and not result.get("need_code") and not result.get("need_choice"):
        throttle_hit(key)
    if result.get("ok"):
        from datetime import datetime

        from ..scraper.scheduler import IST

        m.login_user = username
        m.status = "Unverified"  # next scheduled check verifies -> Live
        m.last_check = datetime.now(IST).strftime("%d %b %H:%M")
        checker._backoff_until.pop(name, None)  # fresh session, no old penalty
        audit(db, me.username, "logged in monitor session", target=name, ip=ip)
        db.commit()
    if result.get("shot"):
        result["shot"] = signed_media_url(result["shot"])
    return result


@router.get("/{name}/weblogin-shot")
def weblogin_shot(
    name: str = MonitorPath,
    _: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    """Fresh screenshot of the in-progress login browser (live view).

    Only exists while a challenge/code step is parked server-side; otherwise
    {"shot": None}. Super-admin only, like the login itself.
    """
    from ..scraper import weblogin as WL

    m = db.query(models.Monitor).filter_by(name=name).first()
    if m is None:
        raise HTTPException(404, "Session not found.")
    result = WL.live_shot(name)
    if result.get("shot"):
        result["shot"] = signed_media_url(result["shot"])
    return result


@router.post("/{name}/weblogin-grab")
def weblogin_grab(
    request: Request,
    name: str = MonitorPath,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    """Pick up the parked browser's session if the admin already finished
    the login in the visible window. Never starts a new login attempt."""
    from datetime import datetime

    from ..scraper import checker
    from ..scraper import weblogin as WL
    from ..scraper.scheduler import IST

    m = db.query(models.Monitor).filter_by(name=name).first()
    if m is None:
        raise HTTPException(404, "Session not found.")
    result = WL.grab_session(name)
    if result.get("ok"):
        m.status = "Unverified"  # next scheduled check verifies -> Live
        m.last_check = datetime.now(IST).strftime("%d %b %H:%M")
        checker._backoff_until.pop(name, None)
        audit(db, me.username, "grabbed monitor session", target=name, ip=client_ip(request))
        db.commit()
    if result.get("shot"):
        result["shot"] = signed_media_url(result["shot"])
    return result
