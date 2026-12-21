"""Sends email through Amazon SES or any SMTP server, in the background."""
import asyncio
import html
import logging
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any, Optional

from . import config

log = logging.getLogger(__name__)
_tasks: set[asyncio.Task] = set()  # kept so they are not collected before they finish
_ses: Any = None


def enabled() -> bool:
    return config.MAIL_BACKEND in ("ses", "smtp") and bool(config.MAIL_FROM and config.PUBLIC_URL)


def one_line(text: str, limit: int = 120) -> str:
    """Text fit for a subject: no line breaks or control characters, not too long."""
    text = re.sub(r"[\x00-\x1f\x7f\u2028\u2029\x85]+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _send_now(msg: EmailMessage) -> None:
    global _ses
    if config.MAIL_BACKEND == "ses":
        if _ses is None:
            import boto3  # only needed for SES

            _ses = boto3.client("sesv2", region_name=config.AWS_REGION)
        _ses.send_email(Content={"Raw": {"Data": msg.as_bytes()}})
        return
    context = ssl.create_default_context()
    smtp_class = smtplib.SMTP_SSL if config.SMTP_SECURITY == "ssl" else smtplib.SMTP
    kwargs = {"context": context} if config.SMTP_SECURITY == "ssl" else {}
    with smtp_class(config.SMTP_HOST, config.SMTP_PORT, timeout=30, **kwargs) as smtp:
        if config.SMTP_SECURITY == "starttls":
            smtp.starttls(context=context)
        if config.SMTP_USER:
            smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
        smtp.send_message(msg)


def send_later(to: str, subject: str, text: str, html_body: Optional[str] = None) -> bool:
    """Queue an email. Returns False when email is off. Failures are logged, not raised."""
    if not enabled() or not parseaddr(to)[1]:
        return False
    msg = EmailMessage()
    msg["From"] = config.MAIL_FROM
    msg["To"] = to
    msg["Subject"] = one_line(subject, 200)
    msg.set_content(text)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    async def run() -> None:
        try:
            await asyncio.to_thread(_send_now, msg)
        except Exception:
            log.exception("Could not send the email %r", msg["Subject"])

    task = asyncio.get_running_loop().create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


_DOES = {"editor": "edit", "commenter": "comment on", "viewer": "view"}


def share_email(sharer: str, title: str, role: str, url: str) -> tuple[str, str, str]:
    """Subject, text and HTML telling someone a board was shared with them."""
    title = one_line(title) or "Untitled"
    site = re.sub(r"^https?://", "", config.PUBLIC_URL)
    does = _DOES.get(role, "view")
    subject = f"{sharer} shared “{title}” with you"
    text = (
        f"{sharer} added you to the board “{title}” on {site}. You can {does} it.\n\n"
        f"Open it: {url}\n\n"
        f"You got this email because {sharer} added you by name.\n"
    )
    e = html.escape
    body = (
        '<div style="font-family:system-ui,sans-serif;font-size:15px;line-height:1.5;color:#1e1e1e;max-width:480px">'
        f"<p><b>{e(sharer)}</b> added you to the board <b>“{e(title)}”</b> on {e(site)}. You can {does} it.</p>"
        f'<p><a href="{e(url)}" style="display:inline-block;padding:10px 18px;border-radius:8px;background:#5b67c7;'
        f'color:#fff;text-decoration:none">Open the board</a></p>'
        f'<p style="color:#6b6b6b;font-size:13px">You got this email because {e(sharer)} added you by name.</p></div>'
    )
    return subject, text, body
