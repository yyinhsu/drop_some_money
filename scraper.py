"""
Web scraper that extracts product price and stock info from apparel URLs.

Strategy (tried in order):
  1. JSON-LD schema.org Product data  (most reliable when present)
  2. Open Graph / meta product tags
  3. Common CSS selectors used by Shopify, WooCommerce, etc.
  4. Fallback: page <title> for product name
"""

import re
import json
import logging
import httpx
from bs4 import BeautifulSoup
from typing import Optional

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}


def extract_price_from_text(text: str) -> Optional[float]:
    """Parse a price value from a string like '$99.99', '99,99 €', '1,299.00'."""
    if not text:
        return None
    # Remove currency symbols and whitespace, keep digits, dots, commas
    cleaned = re.sub(r"[^\d.,]", " ", text.strip())
    # Match price patterns: 1,299.99 or 99.99 or 1.299,99 (European)
    matches = re.findall(r"\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?", cleaned)
    for m in matches:
        # Normalise: if last separator is comma treat as decimal (European format)
        if "," in m and "." not in m:
            # Could be 1,299 (thousands) or 99,99 (decimal)
            parts = m.split(",")
            if len(parts) == 2 and len(parts[1]) == 2:
                m = m.replace(",", ".")
            else:
                m = m.replace(",", "")
        else:
            m = m.replace(",", "")  # remove thousands separators
        try:
            price = float(m)
            if 0.01 <= price <= 100_000:
                return price
        except ValueError:
            continue
    return None


async def scrape_product(url: str) -> dict:
    """Fetch URL and extract product name, price, currency, stock status, image."""
    result: dict = {
        "name": None,
        "price": None,
        "currency": "USD",
        "in_stock": None,
        "image_url": None,
        "error": None,
    }

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=30,
            headers=_HEADERS,
        ) as client:
            response = await client.get(url)
            response.raise_for_status()

        soup = BeautifulSoup(response.text, "lxml")

        _try_jsonld(soup, result)
        _try_meta_tags(soup, result)
        _try_css_selectors(soup, result)

        # Last-resort: grab <title> for name
        if not result["name"]:
            title_tag = soup.find("title")
            if title_tag:
                result["name"] = title_tag.get_text(strip=True)[:300]

    except httpx.HTTPStatusError as exc:
        result["error"] = f"HTTP {exc.response.status_code}"
    except httpx.TimeoutException:
        result["error"] = "Request timed out"
    except Exception as exc:
        result["error"] = str(exc)

    return result


# ── Private helpers ────────────────────────────────────────────────────────────

def _try_jsonld(soup: BeautifulSoup, result: dict) -> None:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            raw = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue

        # Normalise to a flat list of objects
        nodes: list = []
        if isinstance(raw, list):
            nodes = raw
        elif isinstance(raw, dict):
            if raw.get("@type") == "Product":
                nodes = [raw]
            elif "@graph" in raw:
                nodes = raw["@graph"]

        for node in nodes:
            if not isinstance(node, dict) or node.get("@type") != "Product":
                continue

            if not result["name"]:
                result["name"] = node.get("name")

            if not result["image_url"]:
                img = node.get("image")
                if isinstance(img, list) and img:
                    first = img[0]
                    result["image_url"] = first if isinstance(first, str) else first.get("url")
                elif isinstance(img, str):
                    result["image_url"] = img
                elif isinstance(img, dict):
                    result["image_url"] = img.get("url")

            offers = node.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}

            if isinstance(offers, dict) and result["price"] is None:
                raw_price = offers.get("price") or offers.get("lowPrice")
                if raw_price is not None:
                    try:
                        result["price"] = float(str(raw_price).replace(",", ""))
                    except ValueError:
                        pass
                result["currency"] = offers.get("priceCurrency", result["currency"]) or result["currency"]

                if result["in_stock"] is None:
                    avail = offers.get("availability", "")
                    if "InStock" in avail:
                        result["in_stock"] = True
                    elif any(s in avail for s in ("OutOfStock", "SoldOut", "Discontinued", "PreOrder")):
                        result["in_stock"] = False

            if result["name"] and result["price"] is not None:
                return


def _try_meta_tags(soup: BeautifulSoup, result: dict) -> None:
    def _meta(prop: str) -> Optional[str]:
        tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
        return tag.get("content", "").strip() if tag else None

    if not result["name"]:
        result["name"] = _meta("og:title") or _meta("twitter:title")

    if not result["image_url"]:
        result["image_url"] = _meta("og:image") or _meta("twitter:image")

    if result["price"] is None:
        for prop in ("product:price:amount", "og:price:amount"):
            val = _meta(prop)
            if val:
                price = extract_price_from_text(val)
                if price:
                    result["price"] = price
                    break

    currency = _meta("product:price:currency") or _meta("og:price:currency")
    if currency:
        result["currency"] = currency


def _try_css_selectors(soup: BeautifulSoup, result: dict) -> None:
    # ── Price ──────────────────────────────────────────────────────────────────
    if result["price"] is None:
        price_selectors = [
            "span[itemprop='price']",
            "[data-product-price]",
            "[data-price]",
            ".product__price .price-item--sale",
            ".product__price .price-item--regular",
            ".product__price",
            ".product-price__price",
            ".price--sale",
            ".price .amount",
            ".current-price",
            "[class*='sale-price']",
            "[class*='current-price']",
            "[class*='product-price']",
            "span.price",
        ]
        for sel in price_selectors:
            el = soup.select_one(sel)
            if not el:
                continue
            text = (
                el.get("content")
                or el.get("data-product-price")
                or el.get("data-price")
                or el.get_text(strip=True)
            )
            price = extract_price_from_text(text)
            if price:
                result["price"] = price
                break

    # ── Stock ──────────────────────────────────────────────────────────────────
    if result["in_stock"] is None:
        oos_selectors = [
            "[class*='sold-out']",
            "[class*='out-of-stock']",
            "[class*='unavailable']",
            "button[disabled][class*='add-to-cart']",
            "button[disabled][class*='AddToCart']",
        ]
        for sel in oos_selectors:
            if soup.select_one(sel):
                result["in_stock"] = False
                break

    if result["in_stock"] is None:
        atc = soup.select_one(
            "button[class*='add-to-cart']:not([disabled]), "
            "button[class*='add_to_cart']:not([disabled]), "
            "button[class*='AddToCart']:not([disabled]), "
            "button[id*='add-to-cart']:not([disabled])"
        )
        if atc:
            result["in_stock"] = True
