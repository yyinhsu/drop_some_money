"""
Sends notifications via email (SMTP) and/or a Discord/Slack-compatible webhook.
Configure credentials in .env (see .env.example).
"""

import asyncio
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import aiosmtplib
import httpx

from config import settings

logger = logging.getLogger(__name__)


async def send_notification(subject: str, message: str) -> None:
    tasks = []

    if settings.NOTIFY_EMAIL and settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
        tasks.append(_send_email(subject, message))

    if settings.WEBHOOK_URL:
        tasks.append(_send_webhook(subject, message))

    if not tasks:
        logger.warning("No notification channel configured — skipping notification: %s", subject)
        return

    results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, Exception):
            logger.error("Notification delivery failed: %s", result)


async def _send_email(subject: str, body: str) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[Wishlist] {subject}"
    msg["From"] = settings.SMTP_USERNAME
    msg["To"] = settings.NOTIFY_EMAIL

    html_body = f"""
    <html><body style="font-family:sans-serif;max-width:600px;margin:auto;padding:20px">
      <h2 style="color:#6366f1">{subject}</h2>
      <p style="font-size:15px;color:#374151">{body}</p>
      <hr style="border:none;border-top:1px solid #e5e7eb;margin:20px 0">
      <p style="font-size:12px;color:#9ca3af">Apparel Wishlist Dashboard</p>
    </body></html>
    """
    msg.attach(MIMEText(body, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    await aiosmtplib.send(
        msg,
        hostname=settings.SMTP_HOST,
        port=settings.SMTP_PORT,
        username=settings.SMTP_USERNAME,
        password=settings.SMTP_PASSWORD,
        start_tls=True,
    )
    logger.info("Email sent: %s → %s", subject, settings.NOTIFY_EMAIL)


async def _send_webhook(subject: str, message: str) -> None:
    # Compatible with Discord webhooks and Slack incoming webhooks
    payload = {
        "content": f"**[Wishlist] {subject}**\n{message}",
        "username": "Wishlist Bot",
    }
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(settings.WEBHOOK_URL, json=payload)
        response.raise_for_status()
    logger.info("Webhook sent: %s", subject)
