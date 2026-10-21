from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from .. import models, schemas
from ..db import get_db
from ..deps import current_user, require_roles
from ..security import audit, client_ip

router = APIRouter(prefix="/schedule", tags=["schedule"])
staff = require_roles("super_admin", "manager")


@router.get("/status")
def schedule_status(db: Session = Depends(get_db), _: models.User = Depends(current_user)):
    import time as _t

    from ..scraper.scheduler import STATUS
    row = db.query(models.Setting).filter_by(key="scraping_paused").first()
    is_paused = row.value.lower() == "true" if row else False
    total = sum(len(p.get("targets", [])) for p in (STATUS.plan or []))
    hb_age = int(_t.time() - (STATUS.heartbeat or 0)) if STATUS.cycle_active else -1
    return {
        "running": STATUS.running and not is_paused,
        "paused": is_paused,
        "cycle_active": STATUS.cycle_active,
        "mode": STATUS.mode,
        "interval_min": STATUS.interval_min,
        "next_run_in_sec": 0 if is_paused else STATUS.next_run_in_sec,
        "last_cycle": STATUS.last_cycle,
        "last_result": "Scraping paused by admin" if is_paused else STATUS.last_result,
        "cycle": {
            "reason": STATUS.cycle_reason,
            "started_at": STATUS.cycle_started_at,
            "current_monitor": STATUS.current_monitor,
            "current_target": STATUS.current_target,
            "current_map": dict(STATUS.current_map or {}),
            "total": total,
            "done": list(STATUS.done or []),
            "plan": STATUS.plan or [],
            "heartbeat_age_sec": hb_age,
            "stalled": bool(STATUS.cycle_active and hb_age > 900),
            "following_progress": dict(STATUS.following_progress or {}),
            "following_saved": dict(STATUS.following_saved or {}),
            "following_saves": list(STATUS.following_saves or []),
            "phase": STATUS.phase or "",
            "phases": dict(STATUS.phases or {}),
            "phase_detail": dict(STATUS.phase_detail or {}),
            "phase_since": dict(STATUS.phase_since or {}),
            "rest_until": float(STATUS.rest_until or 0.0),
            "backoffs": dict(STATUS.backoffs or {}),
        },
    }


@router.post("/toggle")
def toggle_scraping(
    request: Request,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    from ..scraper.scheduler import STATUS
    row = db.query(models.Setting).filter_by(key="scraping_paused").first()
    is_paused = row.value.lower() == "true" if row else False
    new_paused = not is_paused
    if row:
        row.value = "true" if new_paused else "false"
    else:
        db.add(models.Setting(key="scraping_paused", value="true" if new_paused else "false"))
    db.commit()

    STATUS.paused = new_paused
    STATUS.running = not new_paused
    msg = "Scraping stopped by admin." if new_paused else "Scraping resumed by admin."
    db.add(models.AppLog(tone="warn" if new_paused else "ok", message=msg))
    audit(
        db, me.username,
        "stopped scraping" if new_paused else "resumed scraping",
        ip=client_ip(request),
    )
    db.commit()
    return {"ok": True, "paused": new_paused, "running": not new_paused}


@router.put("")
def save_schedule(
    body: schemas.ScheduleIn,
    request: Request,
    me: models.User = Depends(staff),
    db: Session = Depends(get_db),
):
    for key, value in body.model_dump().items():
        row = db.query(models.Setting).filter_by(key=key).first()
        if row:
            row.value = str(value)
        else:
            db.add(models.Setting(key=key, value=str(value)))
    db.commit()
    db.add(models.AppLog(tone="ok", message="Schedule updated by admin."))
    audit(db, me.username, "updated scraping schedule", ip=client_ip(request))
    db.commit()
    return {"ok": True}
