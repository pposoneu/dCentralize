"""Шифрований архів облікових даних (ZIP AES-256) і надсилання поштою."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import smtplib
import ssl
import time
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path

import pyzipper

log = logging.getLogger("strike.credentials")


@dataclass
class Credential:
    name: str
    positions: list[str]
    email: str
    user_id: str
    password: str
    action: str  # created | reset | reactivated | handover
    note: str = ""

    @property
    def login(self) -> str:
        return self.user_id[1:].split(":", 1)[0]


ACTIONS = {"created": "створено", "reset": "новий пароль", "reactivated": "відновлено",
           "handover": "нова особа на посаді — новий пароль"}


def build_archive(creds: list[Credential], out_dir: Path, password: str, public_url: str, server_name: str,
                  title: str = "") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    path = out_dir / f"strike-credentials_{stamp}.zip"
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    w.writerow(["ПІБ", "Посада", "E-mail", "Логін", "Matrix ID", "Пароль", "Дія", "Адреса входу", "Примітка"])
    for c in sorted(creds, key=lambda x: x.name):
        w.writerow([c.name, "; ".join(c.positions), c.email, c.login, c.user_id, c.password,
                    ACTIONS.get(c.action, c.action), public_url, c.note])
    readme = (
        f"Strike — облікові дані {title}\n"
        f"Сформовано: {time.strftime('%d.%m.%Y %H:%M')}\n\n"
        f"Адреса: {public_url}\n"
        f"Сервер: {server_name}\n\n"
        "Як увійти: відкрийте адресу, натисніть «Увійти», у полі «Ім'я користувача» введіть логін\n"
        "(або e-mail), вставте пароль із таблиці. Пароль має 127 символів — копіюйте його цілком,\n"
        "без пробілів на початку і в кінці. Рекомендовано зберегти пароль у менеджері паролів.\n\n"
        "Файл CSV відкривається в Excel (роздільник «;», кодування UTF-8).\n"
        "«Нова особа на посаді»: акаунт посадової скриньки передано новій особі — старий пароль і всі сеанси\n"
        "анульовано, особисті розмови попередника з акаунта прибрано. Під час першого входу Element може\n"
        "попросити ключ відновлення попередника — оберіть «Скинути» (потрібен лише новий пароль).\n"
        "Не пересилайте цей архів і не зберігайте розпакований CSV на спільних комп'ютерах.\n"
    )
    with pyzipper.AESZipFile(path, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as zf:
        zf.setpassword(password.encode())
        zf.setencryption(pyzipper.WZ_AES, nbits=256)
        zf.writestr(f"strike-credentials_{stamp}.csv", "﻿" + buf.getvalue())
        zf.writestr("README.txt", readme)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def _send_mail(settings, to: list[str], subject: str, body: str, attachment: Path | None) -> None:
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(body)
    if attachment:
        msg.add_attachment(attachment.read_bytes(), maintype="application", subtype="zip", filename=attachment.name)
    ctx = ssl.create_default_context()
    if settings.smtp_security == "ssl":
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port or 465, context=ctx, timeout=60)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port or 587, timeout=60)
    with server:
        if settings.smtp_security == "starttls":
            server.starttls(context=ctx)
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


async def send_mail(settings, to: list[str], subject: str, body: str, attachment: Path | None = None) -> bool:
    if not settings.smtp_host:
        log.warning("SMTP не налаштовано — лист «%s» не надіслано", subject)
        return False
    try:
        await asyncio.to_thread(_send_mail, settings, to, subject, body, attachment)
        return True
    except Exception as e:  # noqa: BLE001
        log.error("Не вдалося надіслати лист «%s»: %s", subject, e)
        return False


async def deliver(settings, creds: list[Credential], recipients: list[str], title: str = "", dm=None) -> dict:
    """Створює архів (копія завжди лишається в export/credentials) і надсилає його: в особисті повідомлення від бота
    Strike (dm — Notifier.send) і поштою, якщо SMTP налаштовано. Пароль до архіву не надсилається ніде."""
    if not creds:
        return {"archive": None, "emailed_to": [], "sent_to_strike": [], "count": 0}
    archive = build_archive(creds, settings.export_dir / "credentials", settings.archive_password,
                            settings.public_url, settings.server_name, title)
    lines = [f"• {c.name} — {c.login} ({ACTIONS.get(c.action, c.action)})" + (f": {c.note}" if c.note else "")
             for c in creds]
    body = (
        f"Strike ({settings.public_url}): облікові дані {title}\n\n"
        + "\n".join(lines)
        + "\n\nУ вкладенні — архів; пароль до нього — у Голови.\n"
    )
    in_strike: list[str] = []
    if dm:
        text = (f"Облікові дані Strike {title} ({len(creds)}):\n" + "\n".join(lines) +
                "\n\nАрхів — нижче; пароль до нього — у Голови.")
        try:
            res = await dm("Strike · облікові дані", {"to": recipients, "text": text, "ref": "credentials"},
                           [(archive.name, archive.read_bytes(), "application/zip")])
            in_strike = [x["to"] for x in res.get("sent", [])]
        except LookupError:
            log.info("Архів облікових даних: адресати ще не мають входу в Strike — лише тека export/credentials")
        except Exception as e:  # noqa: BLE001
            log.error("Архів облікових даних у Strike: %s", e)
    ok = await send_mail(settings, recipients, f"Strike: облікові дані ({len(creds)})", body, archive)
    return {"archive": str(archive), "emailed_to": recipients if ok else [], "sent_to_strike": in_strike,
            "count": len(creds)}
