from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..deps import current_user, scraping_paused

router = APIRouter(tags=["data"])

# Activity shows what the scraper FOUND. "Manual scrape" rows are run notes
# from pressing "Scrape now" — they are not detections and they cannot be
# filtered by any button, so they are left out here (the demo build does the
# same, which keeps the two views identical).
_NOT_A_DETECTION = ("Manual scrape",)


def _text(value: str, field: str, *, max_len: int = 200) -> str:
    """Reject input that used to reach the database and blow up the request.

    A NUL byte raised a server error and, worse, the browser then reported it
    as a CORS failure instead of the real problem.
    """
    if "\x00" in value:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{field} contains an invalid character.")
    if len(value) > max_len:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{field} is too long.")
    return value


def _like(value: str) -> str:
    """Escape LIKE wildcards: searching for '%' must not return everything."""
    for ch in ("\\", "%", "_"):
        value = value.replace(ch, "\\" + ch)
    return value


def _date(value: str, field: str) -> datetime:
    """Parse an ISO date, with a clear 422 instead of a silent full dump."""
    raw = value.strip()
    try:
        return datetime.fromisoformat(raw + "T23:59:59.999999" if len(raw) == 10 else raw)
    except Exception:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"{field} must look like 2026-10-19.",
        ) from None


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
    account = _text(account.strip().lower(), "account")
    q = db.query(models.Detection).filter(models.Detection.type.notin_(_NOT_A_DETECTION))
    if account:
        q = q.filter(models.Detection.account.ilike(f"%{_like(account)}%", escape="\\"))
    if type != "All":
        if type in ("Profile update", "Profile change"):
            q = q.filter(models.Detection.type.in_(["Profile update", "Profile change"]))
        else:
            q = q.filter_by(type=type)
    df = _date(date_from, "date_from")
    dt_to = _date(date_to, "date_to")
    q = q.filter(models.Detection.detected_at >= df, models.Detection.detected_at <= dt_to)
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
    paused = scraping_paused(db)
    # While scraping is stopped nothing is live, whatever the stored status
    # says — /sessions reports the same, so the two pages cannot disagree.
    live = 0 if paused else sum(1 for m in monitors if m.status == "Live")
    latest = (
        db.query(models.Detection)
        .filter(models.Detection.type != "Manual scrape")
        .order_by(desc(models.Detection.detected_at))
        .limit(5)
        .all()
    )
    return {
        "targets": targets,
        "paused": paused,
        "sessions": {"total": len(monitors), "live": live},
        "latest": [
            {"id": r.id, "account": r.account, "type": r.type, "detail": r.detail, "detected": r.detected_at.isoformat()}
            for r in latest
        ],
    }
