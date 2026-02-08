# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import io
import json
import time
from pathlib import Path
from typing import Any

from telegram import Update, InputFile
from telegram.ext import Application, CommandHandler, ContextTypes

BASE_DIR = Path(__file__).resolve().parent
USERS_DIR = BASE_DIR / "logs" / "users"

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

ADMIN_IDS = _admin_ids()

def _is_admin(update: Update) -> bool:
    uid = getattr(update.effective_user, "id", None)
    return bool(uid and (uid in ADMIN_IDS))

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

    # часто полезные поля, если они есть
    for k in ("mode", "block_hint", "game_key", "game_title", "chosen_block"):
        if rec.get(k) is not None:
            parts.append(f"{k}={rec.get(k)}")

    return " | ".join(parts)

def _load_user_jsonl(user_id: int) -> list[dict]:
    path = USERS_DIR / f"{user_id}.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out

async def export_user_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update):
        return

    if not context.args:
        await update.message.reply_text("Использование: /export_user <user_id> [limit]\nПример: /export_user 123456789 200")
        return

    try:
        uid = int(context.args[0])
    except Exception:
        await update.message.reply_text("user_id должен быть числом. Пример: /export_user 123456789 200")
        return

    limit = 300
    if len(context.args) >= 2:
        try:
            limit = max(10, min(5000, int(context.args[1])))
        except Exception:
            pass

    recs = _load_user_jsonl(uid)
    if not recs:
        await update.message.reply_text(f"Логов для user_id={uid} нет (logs/users/{uid}.jsonl).")
        return

    recs = recs[-limit:]
    lines = [_render_line(r) for r in recs]
    content = "\n".join(lines).strip() + "\n"

    bio = io.BytesIO(content.encode("utf-8"))
    bio.name = f"user_{uid}_last_{len(recs)}.txt"

    await update.message.reply_document(
        document=InputFile(bio),
        caption=f"Логи user_id={uid} (последние {len(recs)} событий)"
    )

def register_handlers(app: Application) -> None:
    # если ADMIN_IDS пуст — команды не регистрируем
    if not ADMIN_IDS:
        return
    app.add_handler(CommandHandler("export_user", export_user_cmd), group=-50)
