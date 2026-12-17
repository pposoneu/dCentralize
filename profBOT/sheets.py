# sheets.py
# ==========================================
# GOOGLE SHEETS — НЕОБОВ'ЯЗКОВЕ ДУБЛЮВАННЯ
# Реєстр членів тепер у SPILKA. Таблиця лишається для звичних аркушів
# («Вступ до комісій», «Матеріальна допомога», «Скарги», «Відвідуваність»,
# «Кадри — <факультет>»), поки профком нею користується.
# SHEETS_ENABLED=false → усі функції нічого не роблять і не падають.
# У тестовому режимі бойову таблицю підключити неможливо (config.safety_problems).
# ==========================================

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import config

log = logging.getLogger("profbot.sheets")

spreadsheet = None


def connect() -> None:
    global spreadsheet
    if not config.SHEETS_ENABLED:
        log.info("Google Sheets вимкнено (SHEETS_ENABLED=false)")
        return
    try:
        import gspread
        from google.oauth2.service_account import Credentials
        creds = Credentials.from_service_account_file(
            str(config.BASE_DIR / config.GOOGLE_CREDENTIALS_FILE),
            scopes=["https://www.googleapis.com/auth/spreadsheets"])
        spreadsheet = gspread.authorize(creds).open_by_key(config.GOOGLE_SHEET_ID)
        log.info("✅ Google Sheets підключено")
    except Exception as e:
        log.error("❌ Google Sheets: %s", e)
        spreadsheet = None


async def worksheet(name: str, header: list[str] | None = None):
    if spreadsheet is None:
        return None
    try:
        return await asyncio.to_thread(spreadsheet.worksheet, name)
    except Exception:
        if header is None:
            return None
        try:
            ws = await asyncio.to_thread(spreadsheet.add_worksheet, title=name, rows=1000, cols=len(header))
            await asyncio.to_thread(ws.append_row, header)
            return ws
        except Exception as e:
            log.error("Аркуш «%s»: %s", name, e)
            return None


async def append(name: str, row: list, header: list[str] | None = None) -> bool:
    ws = await worksheet(name, header)
    if ws is None:
        return False
    try:
        await asyncio.to_thread(ws.append_row, [str(x) if x is not None else "" for x in row])
        return True
    except Exception as e:
        log.error("Запис у «%s»: %s", name, e)
        return False


async def update_by_id(name: str, match_col: int, match_value: str, updates: dict[int, str],
                       extra_match: tuple[int, str] | None = None) -> bool:
    """Оновлює ОСТАННІЙ рядок, де колонка match_col == match_value (і, за потреби, ще одна колонка)."""
    ws = await worksheet(name)
    if ws is None:
        return False
    try:
        rows = await asyncio.to_thread(ws.get_all_values)
        target = None
        for i, row in enumerate(rows, start=1):
            if len(row) >= match_col and row[match_col - 1] == str(match_value):
                if extra_match and (len(row) < extra_match[0] or row[extra_match[0] - 1] != extra_match[1]):
                    continue
                target = i
        if target is None:
            return False
        for col, value in updates.items():
            await asyncio.to_thread(ws.update_cell, target, col, value)
        return True
    except Exception as e:
        log.error("Оновлення «%s»: %s", name, e)
        return False


async def delete_by_id(name: str, match_col: int, match_value: str) -> bool:
    ws = await worksheet(name)
    if ws is None:
        return False
    try:
        cell = await asyncio.to_thread(ws.find, str(match_value), in_column=match_col)
        if cell:
            await asyncio.to_thread(ws.delete_rows, cell.row)
            return True
    except Exception as e:
        log.error("Видалення з «%s»: %s", name, e)
    return False


async def legacy_dues_total(user_id) -> float:
    """Сума квартальних внесків, підтверджених раніше (аркуш «Оплата внесків», колонки C=User ID, F=Сума)."""
    ws = await worksheet("Оплата внесків")
    if ws is None:
        return 0.0
    rows = await asyncio.to_thread(ws.get_all_values)
    total = 0.0
    for row in rows[1:]:
        if len(row) > 5 and row[2] == str(user_id):
            try:
                total += float(row[5].replace(",", "."))
            except ValueError:
                pass
    return total


def today() -> str:
    return datetime.now().strftime("%d.%m.%Y")
