from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import models, schemas
from ..db import get_db
from ..deps import current_user, require_roles

router = APIRouter(prefix="/schedule", tags=["schedule"])
# Only the super admin can change scraping rhythm.
staff = require_roles("super_admin")


@router.get("/status")
def schedule_status(_: models.User = Depends(current_user)):
    from ..scraper.scheduler import STATUS

    return {
        "running": STATUS.running,
        "cycle_active": STATUS.cycle_active,
        "mode": STATUS.mode,
        "interval_min": STATUS.interval_min,
        "next_run_in_sec": STATUS.next_run_in_sec,
        "last_cycle": STATUS.last_cycle,
        "last_result": STATUS.last_result,
    }


@router.put("")
def save_schedule(
    body: schemas.ScheduleIn,
    _: models.User = Depends(staff),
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
    db.commit()
    return {"ok": True}
