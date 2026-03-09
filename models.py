from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from datetime import datetime
from database import Base


class WishlistItem(Base):
    __tablename__ = "wishlist_items"

    id = Column(Integer, primary_key=True, index=True)
    url = Column(String, unique=True, nullable=False)
    name = Column(String)
    image_url = Column(String)
    notes = Column(String, default="")

    # Notification settings
    check_interval_hours = Column(Integer, default=6)
    notify_on_price_drop = Column(Boolean, default=True)
    notify_on_restock = Column(Boolean, default=True)
    price_drop_threshold_pct = Column(Float, default=5.0)
    alert_price = Column(Float)  # notify when price drops below this value

    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_checked = Column(DateTime)

    prices = relationship(
        "PriceHistory",
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="PriceHistory.scraped_at",
    )
    notification_logs = relationship(
        "NotificationLog",
        back_populates="item",
        cascade="all, delete-orphan",
    )


class PriceHistory(Base):
    __tablename__ = "price_history"

    id = Column(Integer, primary_key=True, index=True)
    item_id = Column(Integer, ForeignKey("wishlist_items.id"), nullable=False)
    price = Column(Float)
    currency = Column(String, default="USD")
    in_stock = Column(Boolean)
    scraped_at = Column(DateTime, default=datetime.utcnow)

    item = relationship("WishlistItem", back_populates="prices")


class NotificationLog(Base):
    __tablename__ = "notification_logs"

    id = Column(Integer, primary_key=True, index=True)
    item_id = Column(Integer, ForeignKey("wishlist_items.id"), nullable=False)
    notification_type = Column(String)  # "price_drop" | "restock" | "alert_price"
    message = Column(String)
    sent_at = Column(DateTime, default=datetime.utcnow)

    item = relationship("WishlistItem", back_populates="notification_logs")
