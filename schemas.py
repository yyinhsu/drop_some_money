from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime


class ItemCreate(BaseModel):
    url: str
    name: Optional[str] = None
    notes: Optional[str] = ""
    check_interval_hours: int = 6
    notify_on_price_drop: bool = True
    notify_on_restock: bool = True
    price_drop_threshold_pct: float = 5.0
    alert_price: Optional[float] = None


class ItemUpdate(BaseModel):
    name: Optional[str] = None
    notes: Optional[str] = None
    check_interval_hours: Optional[int] = None
    notify_on_price_drop: Optional[bool] = None
    notify_on_restock: Optional[bool] = None
    price_drop_threshold_pct: Optional[float] = None
    alert_price: Optional[float] = None


class PricePoint(BaseModel):
    id: int
    price: Optional[float]
    currency: str
    in_stock: Optional[bool]
    scraped_at: datetime

    model_config = {"from_attributes": True}


class ItemWithStats(BaseModel):
    id: int
    url: str
    name: Optional[str]
    image_url: Optional[str]
    notes: Optional[str]
    check_interval_hours: int
    notify_on_price_drop: bool
    notify_on_restock: bool
    price_drop_threshold_pct: float
    alert_price: Optional[float]
    created_at: datetime
    last_checked: Optional[datetime]
    # Computed from price history
    current_price: Optional[float]
    current_currency: str
    in_stock: Optional[bool]
    min_price: Optional[float]
    max_price: Optional[float]
    price_count: int

    model_config = {"from_attributes": True}


class ItemDetail(ItemWithStats):
    price_history: List[PricePoint]


class BulkAddRequest(BaseModel):
    urls: List[str]


class BulkAddResult(BaseModel):
    added: int
    skipped: int
    errors: List[dict]


class NotificationOut(BaseModel):
    id: int
    item_id: int
    notification_type: str
    message: str
    sent_at: datetime

    model_config = {"from_attributes": True}
