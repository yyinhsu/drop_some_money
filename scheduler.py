"""
Background scheduler: every hour it checks which items are due for a price
refresh and scrapes them with a configurable delay between requests.
"""

import asyncio
import logging
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config import settings

logger = logging.getLogger(__name__)
_scheduler = AsyncIOScheduler()


def start_scheduler() -> None:
    _scheduler.add_job(
        _check_due_items,
        trigger="interval",
        hours=1,
        id="check_prices",
        replace_existing=True,
        next_run_time=datetime.utcnow(),  # run once on startup too
    )
    _scheduler.start()
    logger.info("Price-check scheduler started")


async def _check_due_items() -> None:
    from database import SessionLocal
    import models
    from checker import check_item_price

    db = SessionLocal()
    try:
        now = datetime.utcnow()
        all_items = (
            db.query(models.WishlistItem)
            .filter(models.WishlistItem.is_active == True)
            .all()
        )

        due = [
            item.id
            for item in all_items
            if item.last_checked is None
            or (now - item.last_checked) >= timedelta(hours=item.check_interval_hours)
        ]

        logger.info("Scheduler: %d/%d items due for price check", len(due), len(all_items))

        for item_id in due:
            await check_item_price(item_id)
            await asyncio.sleep(settings.REQUEST_DELAY_SECONDS)

    except Exception:
        logger.exception("Error in scheduled price check")
    finally:
        db.close()
