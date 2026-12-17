"""Надсилання листів: запити на підпис, нагадування, сповіщення."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from . import config, db

log = logging.getLogger("corp.mail")


def configured() -> bool:
    return bool(config.settings.smtp_host)


def send(to: str | list[str], subject: str, body: str, attachments: list[tuple[str, bytes, str]] | None = None,
         html: str | None = None, reply_to: str | None = None) -> bool:
    recipients = [to] if isinstance(to, str) else [t for t in to if t]
    recipients = [r for r in recipients if r]
    if not recipients:
        return False
    if not configured():
        db.audit("system", "mail_skipped", ",".join(recipients), {"subject": subject})
        log.info("SMTP не налаштовано — лист «%s» не надіслано", subject)
        return False
    s = config.settings
    msg = EmailMessage()
    msg["From"] = formataddr(("SPILKA · ППОС ОНЕУ", s.smtp_from))
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    for name, content, mime in attachments or []:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(content, maintype=maintype, subtype=subtype, filename=name)
    ctx = ssl.create_default_context()
    if s.smtp_tls.lower() in ("ssl", "smtps") or s.smtp_port == 465:
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=30) as srv:
            if s.smtp_user:
                srv.login(s.smtp_user, s.smtp_password)
            srv.send_message(msg)
    else:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as srv:
            if s.smtp_tls.lower() in ("tls", "starttls"):
                srv.starttls(context=ctx)
            if s.smtp_user:
                srv.login(s.smtp_user, s.smtp_password)
            srv.send_message(msg)
    db.audit("system", "mail_sent", ",".join(recipients), {"subject": subject})
    return True
