from __future__ import annotations

import os
import io
import json
import time
import re
import zipfile
import asyncio
from pathlib import Path
from collections import deque

from telegram import ReplyKeyboardMarkup, KeyboardButton, Update, InputFile
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BTN_SIMPLE = "📚 Обычный режим"
BTN_ADV = "🧠 Расширенный режим"
BTN_EXPORT_ME = "📤 Мои логи (админ)"
BTN_EXPORT_ALL_TODAY = "📤 Логи всех (сегодня)"
BTN_EXPORT_ALL_ZIP = "📦 Логи всех (архив)"
BTN_API_STATUS = "📊 API лимиты (админ)"

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
USERS_DIR = LOG_DIR / "users"
EXPORTS_DIR = LOG_DIR / "exports"

EXPORT_LIMIT_LINES = int(os.environ.get("EXPORT_LIMIT_LINES", "5000"))  # сколько строк макс в txt
EXPORT_ZIP_MAX_MB = int(os.environ.get("EXPORT_ZIP_MAX_MB", "45"))      # безопасный лимит под Telegram

def _admin_ids() -> set[int]:
    raw = (os.environ.get("ADMIN_IDS") or "").strip()
    out = set()
    for x in raw.split(","):
        x = x.strip()
        if x.isdigit():
            out.add(int(x))
    return out

ADMIN_IDS = _admin_ids()

def _is_admin(update: Update) -> bool:
    uid = getattr(update.effective_user, "id", None)
    return bool(uid and uid in ADMIN_IDS)

def main_menu_kb(user_id: int | None = None) -> ReplyKeyboardMarkup:
    is_admin = bool(user_id and user_id in ADMIN_IDS)
    keyboard = [
        [KeyboardButton(BTN_SIMPLE), KeyboardButton(BTN_ADV)],
    ]
    if is_admin:
        keyboard.append([KeyboardButton(BTN_EXPORT_ME)])
        keyboard.append([KeyboardButton(BTN_EXPORT_ALL_TODAY)])
        keyboard.append([KeyboardButton(BTN_EXPORT_ALL_ZIP)])
        keyboard.append([KeyboardButton(BTN_API_STATUS)])
    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выбери режим снизу…",
    )

def _fmt_ts(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except Exception:
        return str(ts)

def _render_line(rec: dict) -> str:
    t = _fmt_ts(rec.get("ts"))
    uid = rec.get("user_id")
    uname = rec.get("username")
    ev = rec.get("event")
    text = (rec.get("text") or "").replace("\n", " ").strip()
    cb = rec.get("callback_data")

    parts = [f"[{t}]", f"uid={uid}", f"@{uname}" if uname else "", f"event={ev}"]
    parts = [p for p in parts if p]
    if cb:
        parts.append(f"cb={cb}")
    if text:
        parts.append(f"text={text}")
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

async def show_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else None
    if update.message:
        await update.message.reply_text(
            "Выбери режим:\n"
            f"• {BTN_SIMPLE} — поиск по базе игр кнопками\n"
            f"• {BTN_ADV} — расширенный режим с советами",
            reply_markup=main_menu_kb(uid),
        )
    raise ApplicationHandlerStop()

async def set_simple_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else None
    context.user_data["mode"] = "simple"
    await update.message.reply_text("Обычный режим включён. Открываю базу игр…", reply_markup=main_menu_kb(uid))
    await __import__("simple_mode").db_entry(update, context)
    raise ApplicationHandlerStop()

async def set_advanced_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else None
    context.user_data["mode"] = "advanced"
    await update.message.reply_text(
        "Расширенный режим включён.\n"
        "Напиши ситуацию одним сообщением (возраст, место, что нужно сделать) — и я подберу игру.",
        reply_markup=main_menu_kb(uid),
    )
    raise ApplicationHandlerStop()

async def export_my_logs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else None
    if not uid or uid not in ADMIN_IDS:
        await update.message.reply_text("⛔ Нет доступа", reply_markup=main_menu_kb(uid))
        raise ApplicationHandlerStop()

    path = USERS_DIR / f"{uid}.jsonl"
    if not path.exists():
        await update.message.reply_text("Логов пока нет. Напиши пару сообщений боту и попробуй снова.", reply_markup=main_menu_kb(uid))
        raise ApplicationHandlerStop()

    recs = await asyncio.to_thread(_load_last_jsonl, path, EXPORT_LIMIT_LINES)
    lines = [_render_line(r) for r in recs]
    content = "\n".join(lines) + "\n"

    bio = io.BytesIO(content.encode("utf-8", errors="ignore"))
    bio.name = f"my_logs_{uid}.txt"
    await update.message.reply_document(document=InputFile(bio), caption=f"Твои логи (последние {len(lines)} событий)")
    raise ApplicationHandlerStop()

async def export_all_today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else None
    if not uid or uid not in ADMIN_IDS:
        await update.message.reply_text("⛔ Нет доступа", reply_markup=main_menu_kb(uid))
        raise ApplicationHandlerStop()

    day = time.strftime("%Y-%m-%d", time.localtime())
    src = LOG_DIR / f"audit_{day}.jsonl"
    if not src.exists():
        await update.message.reply_text("За сегодня общего лога ещё нет.", reply_markup=main_menu_kb(uid))
        raise ApplicationHandlerStop()

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = EXPORTS_DIR / f"audit_{day}_FULL.txt"

    # Собираем читаемый txt со ВСЕМИ строками за сегодня
    def _build_full_txt():
        n = 0
        with src.open("r", encoding="utf-8", errors="ignore") as fin, out_path.open("w", encoding="utf-8") as fout:
            for line in fin:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    fout.write(_render_line(rec) + "\n")
                except Exception:
                    # если строка не JSON — пишем как есть
                    fout.write(line + "\n")
                n += 1
        return n

    total = await asyncio.to_thread(_build_full_txt)

    size_mb = out_path.stat().st_size / (1024 * 1024)
    if size_mb > EXPORT_ZIP_MAX_MB:
        await update.message.reply_text(
            f"TXT за сегодня слишком большой ({size_mb:.1f} MB). "
            f"Используй «{BTN_EXPORT_ALL_ZIP}».",
            reply_markup=main_menu_kb(uid),
        )
        raise ApplicationHandlerStop()

    with out_path.open("rb") as f:
        await update.message.reply_document(
            document=InputFile(f, filename=out_path.name),
            caption=f"Логи всех за сегодня: {total} строк ({size_mb:.1f} MB)"
        )

    raise ApplicationHandlerStop()


async def show_api_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else None
    if not uid or uid not in ADMIN_IDS:
        await update.message.reply_text("⛔ Нет доступа", reply_markup=main_menu_kb(uid))
        raise ApplicationHandlerStop()

    from api_status import get_api_status_text
    text = get_api_status_text()

    # если длинно — отправим файлом
    if len(text) > 3800:
        bio = io.BytesIO(text.encode("utf-8", errors="ignore"))
        day = time.strftime("%Y-%m-%d", time.localtime())
        bio.name = f"api_status_{day}.txt"
        await update.message.reply_document(document=InputFile(bio), caption="📊 API лимиты (файл)")
        raise ApplicationHandlerStop()

    await update.message.reply_text(text, reply_markup=main_menu_kb(uid))
    raise ApplicationHandlerStop()


async def export_all_zip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id if update.effective_user else None
    if not uid or uid not in ADMIN_IDS:
        await update.message.reply_text("⛔ Нет доступа", reply_markup=main_menu_kb(uid))
        raise ApplicationHandlerStop()

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    day = time.strftime("%Y-%m-%d", time.localtime())
    zip_path = EXPORTS_DIR / f"logs_all_{day}.zip"

    def _make_zip():
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            # users logs
            if USERS_DIR.exists():
                for f in USERS_DIR.glob("*.jsonl"):
                    z.write(f, arcname=f"users/{f.name}")
            # today audit
            audit = LOG_DIR / f"audit_{day}.jsonl"
            if audit.exists():
                z.write(audit, arcname=audit.name)

    await asyncio.to_thread(_make_zip)

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    if size_mb > EXPORT_ZIP_MAX_MB:
        await update.message.reply_text(
            f"Архив получился слишком большой ({size_mb:.1f} MB). "
            f"Уменьши объём (почисти логи) или увеличь лимит.",
            reply_markup=main_menu_kb(uid),
        )
        raise ApplicationHandlerStop()

    with zip_path.open("rb") as f:
        await update.message.reply_document(
            document=InputFile(f, filename=zip_path.name),
            caption=f"Архив логов всех пользователей ({size_mb:.1f} MB)"
        )

    raise ApplicationHandlerStop()

async def guard_simple_mode_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    uid = update.effective_user.id if update.effective_user else None
    mode = context.user_data.get("mode")
    text = update.message.text.strip()

    if text.startswith("/"):
        return

    if text in (BTN_SIMPLE, BTN_ADV, BTN_EXPORT_ME, BTN_EXPORT_ALL_TODAY, BTN_EXPORT_ALL_ZIP):
        return

    if mode == "simple":
        await update.message.reply_text(
            "Ты в 📚 обычном режиме.\n"
            "Пользуйся базой игр (кнопки под сообщением с блоками),\n"
            f"или переключись на {BTN_ADV}.",
            reply_markup=main_menu_kb(uid),
        )
        raise ApplicationHandlerStop()

def register_mode_menu_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("start", show_menu), group=-200)
    app.add_handler(CommandHandler("menu", show_menu), group=-200)

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, guard_simple_mode_text), group=-190)

    app.add_handler(MessageHandler(filters.Regex(r"^📚\s*Обычный режим$"), set_simple_mode), group=-180)
    app.add_handler(MessageHandler(filters.Regex(r"^🧠\s*Расширенный режим$"), set_advanced_mode), group=-180)
    app.add_handler(MessageHandler(filters.Regex(r"^📤\s*Мои логи"), export_my_logs), group=-180)
    app.add_handler(MessageHandler(filters.Regex(r"^📤\s*Логи всех"), export_all_today), group=-180)
    app.add_handler(MessageHandler(filters.Regex(r"^📦\s*Логи всех"), export_all_zip), group=-180)
    app.add_handler(MessageHandler(filters.Regex(r"^📊\s*API лимиты"), show_api_status), group=-180)

def register_handlers(app: Application) -> None:
    return register_mode_menu_handlers(app)
