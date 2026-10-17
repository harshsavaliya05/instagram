from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..deps import current_user

router = APIRouter(tags=["data"])


@router.get("/activity")
def activity(
    account: str = "",
    type: str = "All",
    date_from: str = "2020-01-01",
    date_to: str = "2999-12-31",
    limit: int = Query(500, ge=1, le=5000),
    _: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    q = db.query(models.Detection)
    if account:
        q = q.filter(models.Detection.account.ilike(f"%{account.strip().lower()}%"))
    if type != "All":
        if type in ("Profile update", "Profile change"):
            q = q.filter(models.Detection.type.in_(["Profile update", "Profile change"]))
        else:
            q = q.filter_by(type=type)
    try:
        df = datetime.fromisoformat(date_from)
        if len(date_to.strip()) == 10:
            dt_to = datetime.fromisoformat(date_to.strip() + "T23:59:59.999999")
        else:
            dt_to = datetime.fromisoformat(date_to)
        q = q.filter(models.Detection.detected_at >= df, models.Detection.detected_at <= dt_to)
    except Exception:
        pass
    rows = q.order_by(desc(models.Detection.detected_at)).limit(limit).all()
    # Date-wise by UPLOAD time: a post uploaded 9 Oct outranks one uploaded
    # 12 Oct even if spotted later. Events without upload time (follows,
    # photo changes) sort by when they were detected.
    def _sort_key(r):
        ts = r.taken_at or 0
        if ts > 0:
            return (ts, 0, r.id)
        try:
            return (int(r.detected_at.timestamp()), 1, r.id)
        except Exception:
            return (0, 1, r.id)

    rows.sort(key=_sort_key, reverse=True)
    return [
        {
            "id": r.id, "account": r.account, "type": r.type, "detail": r.detail,
            "caption": r.caption, "link": r.link, "media_url": r.media_url,
            "person": r.person, "oldText": r.old_text, "newText": r.new_text,
            "date": r.detected_at.date().isoformat(),
            "detected": r.detected_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/history")
def history(
    account: str,
    type: str = "All",
    date_from: str = "2020-01-01",
    date_to: str = "2999-12-31",
    _: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return activity(account=account.strip().lower(), type=type, date_from=date_from, date_to=date_to, limit=5000, _=_, db=db)


@router.get("/logs")
def logs(
    tone: str = "All",
    limit: int = Query(200, ge=1, le=2000),
    _: models.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    q = db.query(models.AppLog)
    if tone in ("ok", "warn"):
        q = q.filter_by(tone=tone)
    rows = q.order_by(desc(models.AppLog.created_at)).limit(limit).all()
    return [
        {"id": r.id, "tone": r.tone, "message": r.message, "time": r.created_at.isoformat()}
        for r in rows
    ]


@router.get("/settings")
def get_settings(_: models.User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(models.Setting).all()
    return {r.key: r.value for r in rows}


@router.get("/dashboard")
def dashboard(_: models.User = Depends(current_user), db: Session = Depends(get_db)):
    targets = db.query(models.Target).count()
    monitors = db.query(models.Monitor).all()
    live = sum(1 for m in monitors if m.status == "Live")
    latest = (
        db.query(models.Detection).order_by(desc(models.Detection.detected_at)).limit(5).all()
    )
    return {
        "targets": targets,
        "sessions": {"total": len(monitors), "live": live},
        "latest": [
            {"id": r.id, "account": r.account, "type": r.type, "detail": r.detail, "detected": r.detected_at.isoformat()}
            for r in latest
        ],
    }
