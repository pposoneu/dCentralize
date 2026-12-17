# sync_worker.py
# ==========================================
# ОПЕРАЦІЇ З SPILKA / VNESOK З ПОВТОРАМИ
# Кожна операція спершу виконується одразу; якщо рушій недоступний —
# потрапляє в чергу (таблиця outbox) і повторюється з наростаючою паузою
# (2 хв … 6 год), як strike_outbox у SPILKA. Нічого не губиться.
# ==========================================

from __future__ import annotations

import io
import logging

from aiogram import Bot

import database as db
from finance import finance
from registry import registry, RegistryError

log = logging.getLogger("profbot.sync")


class Retry(Exception):
    pass


def _member_id(user_id) -> str:
    s = db.get_student(user_id)
    if not s or not s.get("member_id"):
        raise Retry("запис ще не створено в реєстрі SPILKA")
    return s["member_id"]


async def _download(bot: Bot, file_id: str) -> bytes:
    f = await bot.get_file(file_id)
    buf = io.BytesIO()
    await bot.download_file(f.file_path, destination=buf)
    return buf.getvalue()


async def _run(bot: Bot, op: str, p: dict) -> None:
    reg = registry()
    if op == "upsert_member":
        s = db.get_student(p["user_id"])
        if not s:
            return  # студента вже видалено — нічого робити
        res = await reg.upsert_member({
            "member_id": s.get("member_id"), "tg_id": s["user_id"], "fio": s["fio"], "phone": s["phone"],
            "email": s["email"], "faculty": s["faculty"], "group": s["group"], "form": s["form"],
            "study_type": s["study_type"], "status": p.get("status", s["status"]),
        })
        db.set_student_status(p["user_id"], s["status"], member_id=res["member_id"])
    elif op == "set_status":
        await reg.set_status(p.get("member_id") or _member_id(p["user_id"]), p["status"], p.get("actor", "profBOT"),
                             p.get("note", ""))
    elif op == "bind_tg":
        await reg.bind_tg(p["member_id"], p["user_id"], p.get("actor", "profBOT"))
    elif op == "add_document":
        member_id = p.get("member_id") or _member_id(p["user_id"])
        content = await _download(bot, p["file_id"])
        await reg.add_document(member_id, p["kind"], p["title"], p["name"], p["mime"], content, p.get("meta", {}))
    elif op == "report_charge":
        member_id = p.get("member_id") or _member_id(p["tg_id"])
        await finance().report_charge({**p, "member_id": member_id})
    elif op == "match_legacy":
        s = db.get_student(p["user_id"])
        if not s or s["status"] != "legacy":
            return
        found = await reg.find_member(tg_id=s["user_id"], phone=s["phone"])
        if found:
            db.set_student_status(s["user_id"], "member" if found["status"] == "member" else found["status"],
                                  member_id=found["member_id"])
            if found.get("match") == "phone":
                await reg.bind_tg(found["member_id"], s["user_id"], "profBOT: перенос старої бази")
        # не знайдено за tg/телефоном — лишається legacy до ручного зіставлення в SPILKA
    else:
        log.error("Невідома операція черги: %s", op)


async def perform(bot: Bot, op: str, payload: dict) -> bool:
    """True — виконано одразу; False — відкладено в чергу."""
    try:
        await _run(bot, op, payload)
        return True
    except (Retry, RegistryError, Exception) as e:
        log.warning("Операцію %s відкладено: %s", op, e)
        item = db.enqueue(op, payload)
        db.outbox_fail(item, str(e), 1)
        return False


async def process_outbox(bot: Bot) -> None:
    for item in db.outbox_due():
        try:
            await _run(bot, item["op"], item["payload"])
            db.outbox_done(item["id"])
        except Exception as e:
            db.outbox_fail(item["id"], str(e), item["attempts"] + 1)
            if item["attempts"] + 1 in (5, 10):
                log.error("Черга: %s не виконується вже %s раз(и): %s", item["op"], item["attempts"] + 1, e)
