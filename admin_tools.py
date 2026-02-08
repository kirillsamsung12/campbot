# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import io
import json
import time
import asyncio
from pathlib import Path
from collections import deque
from typing import Any

from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton, InputFile
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
    ApplicationHandlerStop,
)

from audit_log import audit_event

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
USERS_DIR = LOG_DIR / "users"

EXPORT_LIMIT_DEFAULT = int(os.environ.get("EXPORT_LIMIT_DEFAULT", "2000"))
EXPORT_LIMIT_MAX = int(os.environ.get("EXPORT_LIMIT_MAX", "20000"))

def _admin_ids() -> set[int]:
    raw = (os.environ.get("ADMIN_IDS") or "").strip()
    out = set()
    for x in raw.split(","):
        x = x.strip()
        if not x:
            continue
        try:
            out.add(int(x))
        except Exception:
            pass
    return out

def _is_admin(update: Update) -> bool:
    uid = getattr(update.effective_user, "id", None)
    return bool(uid and uid in _admin_ids())

def _kb_admin() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📤 Выгрузить TXT (сегодня)", callback_data="admin|export_today")],
        [InlineKeyboardButton("📤 Выгрузить TXT по user_id", callback_data="admin|export_user")],
        [InlineKeyboardButton("❌ Отмена", callback_data="admin|cancel")],
    ])

def _fmt_ts(ts: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except Exception:
        return str(ts)

def _render_line(rec: dict) -> str:
    t = _fmt_ts(rec.get("ts"))
    ev = rec.get("event")
    uid = rec.get("user_id")
    uname = rec.get("username")
    text = (rec.get("text") or "").replace("\n", " ").strip()
    cb = rec.get("callback_data")

    parts = [f"[{t}]", f"uid={uid}", f"@{uname}" if uname else "", f"event={ev}"]
    parts = [p for p in parts if p]
    if cb:
        parts.append(f"cb={cb}")
    if text:
        parts.append(f"text={text}")
    for k in ("mode", "block_hint", "chosen_block", "game_key", "game_title"):
        if rec.get(k) is not None:
            parts.append(f"{k}={rec.get(k)}")
    return " | ".join(parts)

def _load_last_jsonl(path: Path, limit: int) -> list[dict]:
    if not path.exists():
        return []
    dq = deque(maxlen=limit)
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                dq.append(json.loads(line))
            except Exception:
                continue
    return list(dq)

async def _send_txt(update: Update, filename: str, content: str, caption: str) -> None:
    bio = io.BytesIO(content.encode("utf-8", errors="ignore"))
    bio.name = filename
    await update.effective_chat.send_document(document=InputFile(bio), caption=caption)

async def cmd_myid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = getattr(update.effective_user, "id", None)
    uname = getattr(update.effective_user, "username", None)
    await update.message.reply_text(f"Ваш user_id: {uid}\nusername: @{uname}" if uname else f"Ваш user_id: {uid}")

async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update):
        await update.message.reply_text("⛔ Нет доступа. Если это твой бот — добавь свой user_id в ADMIN_IDS в .env.\nПроверь /myid")
        return
    await update.message.reply_text("Админ-панель:", reply_markup=_kb_admin())

async def on_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if not _is_admin(update):
        try:
            await q.answer("⛔ Нет доступа", show_alert=True)
        except Exception:
            pass
        raise ApplicationHandlerStop()

    data = q.data or ""
    try:
        await q.answer()
    except Exception:
        pass

    if data == "admin|cancel":
        context.user_data.pop("admin_waiting_uid", None)
        try:
            await q.message.edit_text("Ок.", reply_markup=_kb_admin())
        except Exception:
            pass
        raise ApplicationHandlerStop()

    if data == "admin|export_today":
        limit = min(EXPORT_LIMIT_MAX, EXPORT_LIMIT_DEFAULT)
        day = time.strftime("%Y-%m-%d", time.localtime())
        path = LOG_DIR / f"audit_{day}.jsonl"

        await audit_event("admin_export_today", update=update, context=context, path=str(path), limit=limit)

        recs = await asyncio.to_thread(_load_last_jsonl, path, limit)
        if not recs:
            try:
                await q.message.edit_text("Логов за сегодня нет.", reply_markup=_kb_admin())
            except Exception:
                pass
            raise ApplicationHandlerStop()

        lines = [_render_line(r) for r in recs]
        content = "\n".join(lines) + "\n"
        fname = f"audit_{day}_last_{len(lines)}.txt"
        await _send_txt(update, fname, content, f"Логи за сегодня ({len(lines)} событий)")
        raise ApplicationHandlerStop()

    if data == "admin|export_user":
        context.user_data["admin_waiting_uid"] = True
        await audit_event("admin_export_user_wait", update=update, context=context)
        try:
            await q.message.edit_text("Пришли user_id числом (пример: 123456789).", reply_markup=_kb_admin())
        except Exception:
            pass
        raise ApplicationHandlerStop()

async def on_admin_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update):
        return
    if not context.user_data.get("admin_waiting_uid"):
        return
    raw = (update.message.text or "").strip()
    if not raw.isdigit():
        await update.message.reply_text("Нужно число user_id. Пример: 123456789")
        raise ApplicationHandlerStop()

    uid = int(raw)
    limit = min(EXPORT_LIMIT_MAX, EXPORT_LIMIT_DEFAULT)
    path = USERS_DIR / f"{uid}.jsonl"

    await audit_event("admin_export_user", update=update, context=context, user_id_target=uid, path=str(path), limit=limit)

    recs = await asyncio.to_thread(_load_last_jsonl, path, limit)
    if not recs:
        await update.message.reply_text(f"Логов для user_id={uid} нет (файл {path.name} не найден/пуст).")
        context.user_data["admin_waiting_uid"] = False
        raise ApplicationHandlerStop()

    lines = [_render_line(r) for r in recs]
    content = "\n".join(lines) + "\n"
    fname = f"user_{uid}_last_{len(lines)}.txt"
    await _send_txt(update, fname, content, f"Логи user_id={uid} ({len(lines)} событий)")
    context.user_data["admin_waiting_uid"] = False
    raise ApplicationHandlerStop()

def register_handlers(app: Application) -> None:
    # регистрируем всегда (чтобы /admin не молчал)
    app.add_handler(CommandHandler("myid", cmd_myid), group=-70)
    app.add_handler(CommandHandler("admin", cmd_admin), group=-70)
    app.add_handler(CallbackQueryHandler(on_admin_callback, pattern=r"^admin\|"), group=-70)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_admin_text), group=-70)
