"""
Apparel Wishlist Dashboard — FastAPI backend
Run: uvicorn main:app --reload
"""

import logging
from datetime import datetime
from typing import List, Optional

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import Session

import models
import schemas
from checker import check_item_price
from config import settings
from database import Base, engine, get_db
from notifier import send_notification
from scheduler import start_scheduler

# Create all tables
Base.metadata.create_all(bind=engine)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="Apparel Wishlist Dashboard", version="1.0.0")
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.on_event("startup")
async def _startup() -> None:
    start_scheduler()


# ── Serve SPA ──────────────────────────────────────────────────────────────────

@app.get("/", include_in_schema=False)
async def serve_spa():
    return FileResponse("static/index.html")


# ── Items ──────────────────────────────────────────────────────────────────────

@app.get("/api/items", response_model=List[schemas.ItemWithStats])
def list_items(db: Session = Depends(get_db)):
    items = (
        db.query(models.WishlistItem)
        .filter(models.WishlistItem.is_active == True)
        .order_by(models.WishlistItem.id.desc())
        .all()
    )
    return [_item_with_stats(i) for i in items]


@app.post("/api/items", response_model=schemas.ItemWithStats, status_code=201)
async def add_item(
    payload: schemas.ItemCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    existing = (
        db.query(models.WishlistItem)
        .filter(models.WishlistItem.url == payload.url)
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="URL already in wishlist")

    item = models.WishlistItem(
        url=payload.url,
        name=payload.name,
        notes=payload.notes or "",
        check_interval_hours=payload.check_interval_hours,
        notify_on_price_drop=payload.notify_on_price_drop,
        notify_on_restock=payload.notify_on_restock,
        price_drop_threshold_pct=payload.price_drop_threshold_pct,
        alert_price=payload.alert_price,
    )
    db.add(item)
    db.commit()
    db.refresh(item)

    # Kick off initial scrape immediately in background
    background_tasks.add_task(check_item_price, item.id)

    return _item_with_stats(item)


# NOTE: /api/items/bulk must be declared BEFORE /api/items/{item_id}
@app.post("/api/items/bulk", response_model=schemas.BulkAddResult)
async def bulk_add_items(
    payload: schemas.BulkAddRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    added, skipped, errors = 0, 0, []

    for raw_url in payload.urls:
        url = raw_url.strip()
        if not url:
            continue
        try:
            exists = (
                db.query(models.WishlistItem)
                .filter(models.WishlistItem.url == url)
                .first()
            )
            if exists:
                skipped += 1
                continue

            item = models.WishlistItem(
                url=url,
                notify_on_price_drop=True,
                notify_on_restock=True,
                price_drop_threshold_pct=5.0,
                check_interval_hours=settings.CHECK_INTERVAL_HOURS,
            )
            db.add(item)
            db.commit()
            db.refresh(item)
            added += 1
            background_tasks.add_task(check_item_price, item.id)
        except Exception as exc:
            db.rollback()
            errors.append({"url": url, "error": str(exc)})

    return schemas.BulkAddResult(added=added, skipped=skipped, errors=errors)


@app.get("/api/items/{item_id}", response_model=schemas.ItemDetail)
def get_item(item_id: int, db: Session = Depends(get_db)):
    item = _get_or_404(item_id, db)
    base = _item_with_stats(item)
    base["price_history"] = [
        schemas.PricePoint(
            id=p.id,
            price=p.price,
            currency=p.currency,
            in_stock=p.in_stock,
            scraped_at=p.scraped_at,
        )
        for p in item.prices
    ]
    return base


@app.put("/api/items/{item_id}", response_model=schemas.ItemWithStats)
def update_item(
    item_id: int, payload: schemas.ItemUpdate, db: Session = Depends(get_db)
):
    item = _get_or_404(item_id, db)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return _item_with_stats(item)


@app.delete("/api/items/{item_id}")
def delete_item(item_id: int, db: Session = Depends(get_db)):
    item = _get_or_404(item_id, db)
    db.delete(item)
    db.commit()
    return {"ok": True}


@app.post("/api/items/{item_id}/check")
async def manual_check(
    item_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    _get_or_404(item_id, db)
    background_tasks.add_task(check_item_price, item_id)
    return {"ok": True, "message": "Price check started"}


@app.get("/api/items/{item_id}/prices", response_model=List[schemas.PricePoint])
def get_price_history(item_id: int, db: Session = Depends(get_db)):
    _get_or_404(item_id, db)
    rows = (
        db.query(models.PriceHistory)
        .filter(models.PriceHistory.item_id == item_id)
        .order_by(models.PriceHistory.scraped_at)
        .all()
    )
    return rows


# ── Stats ──────────────────────────────────────────────────────────────────────

@app.get("/api/stats")
def get_stats(db: Session = Depends(get_db)):
    active = db.query(models.WishlistItem).filter(models.WishlistItem.is_active == True)
    total = active.count()

    items = active.all()
    in_stock = sum(1 for i in items if _latest_price(i) and _latest_price(i).in_stock is True)
    out_of_stock = sum(1 for i in items if _latest_price(i) and _latest_price(i).in_stock is False)
    never_checked = sum(1 for i in items if i.last_checked is None)

    return {
        "total": total,
        "in_stock": in_stock,
        "out_of_stock": out_of_stock,
        "never_checked": never_checked,
    }


# ── Notifications ──────────────────────────────────────────────────────────────

@app.get("/api/notifications", response_model=List[schemas.NotificationOut])
def get_notifications(limit: int = 100, db: Session = Depends(get_db)):
    return (
        db.query(models.NotificationLog)
        .order_by(models.NotificationLog.sent_at.desc())
        .limit(limit)
        .all()
    )


@app.post("/api/notifications/test")
async def test_notification():
    await send_notification(
        "Test notification",
        "Your Apparel Wishlist dashboard notifications are working correctly!",
    )
    return {"ok": True}


# ── Settings info ──────────────────────────────────────────────────────────────

@app.get("/api/settings")
def get_settings_info():
    return {
        "email_configured": bool(settings.SMTP_USERNAME and settings.SMTP_PASSWORD and settings.NOTIFY_EMAIL),
        "notify_email": settings.NOTIFY_EMAIL or None,
        "webhook_configured": bool(settings.WEBHOOK_URL),
        "check_interval_hours": settings.CHECK_INTERVAL_HOURS,
    }


# ── Private helpers ────────────────────────────────────────────────────────────

def _get_or_404(item_id: int, db: Session) -> models.WishlistItem:
    item = db.query(models.WishlistItem).filter(models.WishlistItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item


def _latest_price(item: models.WishlistItem) -> Optional[models.PriceHistory]:
    return item.prices[-1] if item.prices else None


def _item_with_stats(item: models.WishlistItem) -> dict:
    prices = [p.price for p in item.prices if p.price is not None]
    latest = _latest_price(item)
    return {
        "id": item.id,
        "url": item.url,
        "name": item.name,
        "image_url": item.image_url,
        "notes": item.notes,
        "check_interval_hours": item.check_interval_hours,
        "notify_on_price_drop": item.notify_on_price_drop,
        "notify_on_restock": item.notify_on_restock,
        "price_drop_threshold_pct": item.price_drop_threshold_pct,
        "alert_price": item.alert_price,
        "created_at": item.created_at,
        "last_checked": item.last_checked,
        "current_price": latest.price if latest else None,
        "current_currency": (latest.currency if latest else None) or "USD",
        "in_stock": latest.in_stock if latest else None,
        "min_price": min(prices) if prices else None,
        "max_price": max(prices) if prices else None,
        "price_count": len(prices),
    }
