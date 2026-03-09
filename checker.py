"""
Core price-checking logic, isolated from FastAPI so the scheduler can import
it without circular-import issues.
"""

import logging
from datetime import datetime

from database import SessionLocal
import models
from scraper import scrape_product
from notifier import send_notification

logger = logging.getLogger(__name__)


async def check_item_price(item_id: int) -> None:
    """Scrape the item URL, record the price, and fire notifications if warranted."""
    db = SessionLocal()
    try:
        item: models.WishlistItem | None = (
            db.query(models.WishlistItem).filter(models.WishlistItem.id == item_id).first()
        )
        if not item or not item.is_active:
            return

        logger.info("Checking item %d: %s", item_id, item.url)
        scraped = await scrape_product(item.url)

        item.last_checked = datetime.utcnow()

        if scraped.get("error"):
            logger.warning("Scrape error for item %d: %s", item_id, scraped["error"])
            db.commit()
            return

        # Auto-fill name / image on first successful scrape
        if scraped.get("name") and not item.name:
            item.name = scraped["name"][:500]
        if scraped.get("image_url") and not item.image_url:
            item.image_url = scraped["image_url"]

        # Fetch the previous (most-recent) price entry before inserting the new one
        prev: models.PriceHistory | None = (
            db.query(models.PriceHistory)
            .filter(models.PriceHistory.item_id == item_id)
            .order_by(models.PriceHistory.scraped_at.desc())
            .first()
        )

        new_entry = models.PriceHistory(
            item_id=item_id,
            price=scraped.get("price"),
            currency=scraped.get("currency", "USD"),
            in_stock=scraped.get("in_stock"),
            scraped_at=datetime.utcnow(),
        )
        db.add(new_entry)

        # Evaluate and send notifications
        await _check_notifications(item, scraped, prev, db)

        db.commit()
        logger.info(
            "Item %d updated — price=%.2f in_stock=%s",
            item_id,
            scraped.get("price") or 0,
            scraped.get("in_stock"),
        )
    except Exception:
        logger.exception("Unexpected error checking item %d", item_id)
    finally:
        db.close()


async def _check_notifications(
    item: models.WishlistItem,
    scraped: dict,
    prev: models.PriceHistory | None,
    db,
) -> None:
    current_price: float | None = scraped.get("price")
    current_stock: bool | None = scraped.get("in_stock")
    to_notify: list[dict] = []

    # ── Price-drop notification ────────────────────────────────────────────────
    if item.notify_on_price_drop and current_price and prev and prev.price:
        drop_pct = (prev.price - current_price) / prev.price * 100
        if drop_pct >= item.price_drop_threshold_pct:
            to_notify.append(
                {
                    "type": "price_drop",
                    "subject": f"Price dropped on {item.name or item.url}",
                    "message": (
                        f"Price dropped {drop_pct:.1f}% on {item.name or item.url}!\n"
                        f"Was: {_fmt(prev.price, prev.currency)} → "
                        f"Now: {_fmt(current_price, scraped.get('currency', 'USD'))}\n"
                        f"Link: {item.url}"
                    ),
                }
            )

    # ── Alert-price threshold ─────────────────────────────────────────────────
    if item.alert_price and current_price and current_price <= item.alert_price:
        # Only fire once per crossing (previous price was above threshold)
        if not prev or not prev.price or prev.price > item.alert_price:
            to_notify.append(
                {
                    "type": "alert_price",
                    "subject": f"Target price reached: {item.name or item.url}",
                    "message": (
                        f"'{item.name or item.url}' is now "
                        f"{_fmt(current_price, scraped.get('currency', 'USD'))} "
                        f"— at or below your target of "
                        f"{_fmt(item.alert_price, scraped.get('currency', 'USD'))}!\n"
                        f"Link: {item.url}"
                    ),
                }
            )

    # ── Restock notification ──────────────────────────────────────────────────
    if item.notify_on_restock and current_stock is True:
        if prev and prev.in_stock is False:
            to_notify.append(
                {
                    "type": "restock",
                    "subject": f"Back in stock: {item.name or item.url}",
                    "message": (
                        f"'{item.name or item.url}' is back in stock!\n"
                        f"Current price: {_fmt(current_price, scraped.get('currency', 'USD'))}\n"
                        f"Link: {item.url}"
                    ),
                }
            )

    for notif in to_notify:
        await send_notification(notif["subject"], notif["message"])
        db.add(
            models.NotificationLog(
                item_id=item.id,
                notification_type=notif["type"],
                message=notif["message"],
            )
        )


def _fmt(price: float | None, currency: str = "USD") -> str:
    if price is None:
        return "—"
    symbols = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CAD": "CA$", "AUD": "A$"}
    sym = symbols.get(currency, currency + " ")
    return f"{sym}{price:.2f}"
