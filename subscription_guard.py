# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import time
import logging
from typing import Optional, Tuple

from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

log = logging.getLogger("sub.guard")

REQUIRE_SUB = os.environ.get("REQUIRE_SUB", "0") == "1"
SUB_CHANNEL = (os.environ.get("SUB_CHANNEL") or "").strip()   # @channelusername или -100...
SUB_INVITE = (os.environ.get("SUB_INVITE") or "").strip()

# admins bypass (чтобы /admin и /myid работали всегда)
def _admin_ids() -> set[int]:
    raw = (os.environ.get("ADMIN_IDS") or "").strip()
    out = set()
    for x in raw.split(","):
        x = x.strip()
        if x.isdigit():
            out.add(int(x))
    return out

ADMIN_IDS = _admin_ids()

# cache settings
_CACHE_TTL_DEFAULT = int(os.environ.get("SUB_CACHE_TTL", "30"))
CACHE_TTL_OK = int(os.environ.get("SUB_CACHE_TTL_OK", str(_CACHE_TTL_DEFAULT)))
CACHE_TTL_FAIL = int(os.environ.get("SUB_CACHE_TTL_FAIL", str(min(5, _CACHE_TTL_DEFAULT))))

def _join_keyboard() -> InlineKeyboardMarkup:
    url = SUB_INVITE
    if not url and SUB_CHANNEL.startswith("@"):
        url = f"https://t.me/{SUB_CHANNEL[1:]}"
    rows = []
    if url:
        rows.append([InlineKeyboardButton("📢 Подписаться", url=url)])
    rows.append([InlineKeyboardButton("✅ Проверить подписку", callback_data="check_sub")])
    return InlineKeyboardMarkup(rows)

async def _is_subscribed(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    """
    Проверка подписки через getChatMember + кэш.
    ВАЖНО: бот должен быть админом канала, иначе Telegram может вернуть Chat not found / member list inaccessible.
    """
    if not REQUIRE_SUB:
        return True

    # admin bypass
    if user_id in ADMIN_IDS:
        return True

    if not SUB_CHANNEL:
        return False

    cache = context.bot_data.setdefault("sub_cache", {})  # user_id -> (ts, ok)
    now = time.time()
    rec: Optional[Tuple[float, bool]] = cache.get(user_id)

    if rec:
        ts, ok_cached = rec
        ttl = CACHE_TTL_OK if ok_cached else CACHE_TTL_FAIL
        if ttl > 0 and (now - ts <= ttl):
            return ok_cached

    ok = False
    try:
        member = await context.bot.get_chat_member(chat_id=SUB_CHANNEL, user_id=user_id)
        ok = member.status in ("member", "administrator", "creator")
    except BadRequest as e:
        log.warning("get_chat_member failed: %s", e)
        ok = False
    except TelegramError as e:
        log.warning("get_chat_member telegram error: %s", e)
        ok = False
    except Exception as e:
        log.exception("get_chat_member unexpected error: %s", e)
        ok = False

    ttl_store = CACHE_TTL_OK if ok else CACHE_TTL_FAIL
    if ttl_store > 0:
        cache[user_id] = (now, ok)
    else:
        cache.pop(user_id, None)

    return ok

async def guard_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not REQUIRE_SUB:
        return
    if not update.effective_user:
        return

    ok = await _is_subscribed(context, update.effective_user.id)
    if ok:
        return

    text = (
        "🔒 Доступ к боту только для подписчиков.\n\n"
        "Подпишись на канал и нажми «✅ Проверить подписку»."
    )
    if update.message:
        await update.message.reply_text(text, reply_markup=_join_keyboard())
    raise ApplicationHandlerStop()

async def guard_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not REQUIRE_SUB:
        return
    q = update.callback_query
    if not q or not update.effective_user:
        return

    data = q.data or ""
    try:
        await q.answer()
    except Exception:
        pass

    # кнопка проверки
    if data == "check_sub":
        ok = await _is_subscribed(context, update.effective_user.id)
        if ok:
            try:
                await q.answer("✅ Подписка найдена", show_alert=False)
            except Exception:
                pass
            try:
                await q.message.edit_text("✅ Подписка подтверждена. Теперь можно пользоваться ботом.")
            except Exception:
                pass
            return

        try:
            await q.answer("❌ Подписка не найдена", show_alert=True)
        except Exception:
            pass
        try:
            await q.message.edit_text(
                "🔒 Доступ к боту только для подписчиков.\n\n"
                "Подпишись на канал и нажми «✅ Проверить подписку».",
                reply_markup=_join_keyboard(),
            )
        except Exception:
            pass
        raise ApplicationHandlerStop()

    # остальные callback: только если подписан
    ok = await _is_subscribed(context, update.effective_user.id)
    if ok:
        return

    try:
        await q.answer("🔒 Сначала подпишись на канал", show_alert=True)
    except Exception:
        pass
    try:
        await q.message.edit_text(
            "🔒 Доступ к боту только для подписчиков.\n\n"
            "Подпишись на канал и нажми «✅ Проверить подписку».",
            reply_markup=_join_keyboard(),
        )
    except Exception:
        pass

    raise ApplicationHandlerStop()

def register_handlers(app: Application) -> None:
    # очень ранние группы, чтобы блокировать всё
    app.add_handler(MessageHandler(filters.ALL, guard_message), group=-1000)
    app.add_handler(CallbackQueryHandler(guard_callback, pattern=r".*"), group=-1000)
