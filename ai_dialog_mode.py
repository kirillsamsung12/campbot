from __future__ import annotations

import logging
from typing import Any, Optional

from telegram import Update
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    ContextTypes,
    MessageHandler,
    filters,
)

from formatting import format_ai_hook_message
from ollama_ai_hooks import generate_ai_hook

logger = logging.getLogger(__name__)

DONE_WORDS = {"готово", "стоп", "хватит", "отмена", "выход"}


def _get_state(context: ContextTypes.DEFAULT_TYPE) -> Optional[dict[str, Any]]:
    st = context.user_data.get("ai_dialog")
    if isinstance(st, dict) and st.get("active"):
        return st
    return None


def _combine_avoid(*parts: str) -> str:
    return "\n".join([p.strip() for p in parts if isinstance(p, str) and p.strip()])


async def _finish(update: Update, context: ContextTypes.DEFAULT_TYPE, msg: str) -> None:
    context.user_data.pop("ai_dialog", None)
    await update.message.reply_text(msg)
    raise ApplicationHandlerStop()


async def ai_dialog_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Активируется только если ранее бот включил ai_dialog.
    Пользователь пишет пожелание -> мы генерим новый загон/ЯТ под пожелание.
    """
    if not update.message or not update.message.text:
        return

    st = _get_state(context)
    if not st:
        return  # диалог не активен — не мешаем остальному боту

    text = update.message.text.strip()
    low = text.lower()

    # если пользователь хочет закончить диалог
    if low in DONE_WORDS:
        await _finish(update, context, "Ок, зафиксировал. Если захочешь — нажми «Уникальный загон + ЯТ» ещё раз.")
        return

    # достаём данные
    game = st.get("game")
    game_key = st.get("game_key", "unknown")
    avoid_z0 = st.get("avoid_zagon", "") or ""
    avoid_b0 = st.get("avoid_bright", "") or ""
    last_z = st.get("last_zagon", "") or ""
    last_b = st.get("last_bright", "") or ""
    turn = int(st.get("turn", 1)) + 1

    # копим историю пожеланий (чтобы контекст сохранялся)
    history = st.setdefault("history", [])
    history.append(text)
    # в модель отправляем последние 3 пожелания (чтобы не распухало)
    request_context = " | ".join(history[-3:])

    # комбинируем запреты: оригинал + предыдущий AI-вариант
    avoid_z = _combine_avoid(avoid_z0, last_z)
    avoid_b = _combine_avoid(avoid_b0, last_b)

    # --- берём контекст ситуации/слотов для ИИ ---
    slots = st.get("slots") or context.user_data.get("slots") or {}
    if not isinstance(slots, dict):
        slots = {}
    situation = st.get("situation") or (slots.get("_situation") or "")

    progress = await update.message.reply_text(
        "⏳ Генерирую новый вариант под твоё пожелание… (~30–60 сек)"
    )
    chat_id = update.effective_chat.id
    try:
        hook_coro = generate_ai_hook(
            game=game,
            situation=situation,
            slots=slots,
            model_hint=st.get("model_hint", ""),
            avoid_zagon=avoid_z,
            avoid_bright=avoid_b,
            user_request=request_context,
            turn=turn,
            max_attempts=1,
        )
        hook = await __import__("typing_indicator").run_with_typing(context.bot, chat_id, hook_coro, timeout=240.0)
        try:
            await progress.delete()
        except Exception:
            pass
    except TypeError:
        # Если ты ещё не пропатчил ollama_ai_hooks.py, будет TypeError (нет user_request/turn)
        await update.message.reply_text(
            "Сейчас генератор не поддерживает диалоговые пожелания (нужен патч ollama_ai_hooks.py).\n"
            "Скажи мне — я помогу поправить файл."
        )
        raise ApplicationHandlerStop()
    except Exception as e:
        logger.exception("AI dialog generation failed: %s", e)
        await update.message.reply_text("Не получилось сгенерировать. Попробуй ещё раз или напиши «готово».")
        raise ApplicationHandlerStop()

    if not hook:
        await update.message.reply_text("Не получилось сгенерировать новый вариант. Попробуй иначе сформулировать пожелание.")
        raise ApplicationHandlerStop()

    # сохраняем как текущий AI-хук для игры
    context.user_data.setdefault("ai_hook_cache", {})[game_key] = hook

    # обновляем состояние диалога
    st["turn"] = turn
    st["last_zagon"] = hook.get("zagon", "") or ""
    st["last_bright"] = hook.get("bright_point", "") or ""

    # отвечаем
    msg = format_ai_hook_message(st["last_zagon"], st["last_bright"])
    msg += (
        "\n\n💬 Что улучшим ещё?\n"
        "Напиши пожелание (пример: «сделай смешнее», «без контакта», «тема космос», «короче и динамичнее»)\n"
        "Или напиши «готово» чтобы закончить."
    )
    await update.message.reply_text(msg)
    raise ApplicationHandlerStop()


def register_ai_dialog_handlers(app: Application) -> None:
    # Ставим очень рано, чтобы перехватывать текст до общего обработчика "ситуации"
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, ai_dialog_text_handler), group=-300)
