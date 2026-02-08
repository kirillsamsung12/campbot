from pathlib import Path
import json
import io
"""
ApriGameBot — Telegram-бот для подбора лагерных игр.
"""

import os
import logging
import signal
import asyncio
from typing import Optional

from dotenv import load_dotenv

AI_DIALOG_FOOTER = "\n\nЧто улучшить? Напиши пожелание или 'готово'."
AI_DIALOG_PROMPT_TEXT = '💬 Напиши пожелание (пример: "как Гарри Поттер", "короче", "без контакта") или "готово".'
ADMIN_IDS = set(int(x) for x in (os.environ.get("ADMIN_IDS","").split(",")) if x.strip().isdigit())
BASE_DIR = Path(__file__).resolve().parent
from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton, InputFile, InputFile
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

from data_store import get_store
from slot_parser import normalize_slots
from selection import select_games
from block_hint import detect_block_hint, get_block_label
from formatting import (
    format_game_message,
    format_ai_hook_message,
    format_no_games_message,
    format_question,
    MAX_MESSAGE_LENGTH,
)

async def safe_edit_by_id(bot, chat_id: int, message_id: int, text: str, reply_markup=None):
    """
    Редактирование сообщения по chat_id/message_id (когда нет объекта Message).
    Не падает на 'message is not modified'.
    """
    if reply_markup is None:
        reply_markup = kb_result(chat_id)

    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=reply_markup
        )
    except BadRequest as e:
        if "message is not modified" in str(e).lower():
            return
        raise

from ollama_ai_hooks import generate_ai_hook
from played_store import get_played_set, mark_played, clear_played_set
import re
from audit_log import audit_event


# === Настройка логирования ===

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)



# === Global queue/limit for heavy API calls (LLM + AI) ===
LLM_CONCURRENCY = int(os.environ.get("LLM_CONCURRENCY", "1"))
_LLM_SEM = asyncio.Semaphore(max(1, LLM_CONCURRENCY))
_LLM_Q_LOCK = asyncio.Lock()
_LLM_INFLIGHT = 0

async def run_heavy_queued(awaitable, *, message_to_edit=None, queue_label: str = "Запрос"):
    """Ограничивает параллельность и показывает очередь через edit (если есть message_to_edit)."""
    global _LLM_INFLIGHT
    async with _LLM_Q_LOCK:
        _LLM_INFLIGHT += 1
        pos = _LLM_INFLIGHT
    try:
        # если в очереди есть другие (pos>1), покажем это
        if message_to_edit and pos > 1:
            try:
                await safe_edit(message_to_edit, f"⏳ {queue_label}. В очереди: {pos-1}…", reply_markup=kb_result())
            except Exception:
                pass

        async with _LLM_SEM:
            return await awaitable
    finally:
        async with _LLM_Q_LOCK:
            _LLM_INFLIGHT = max(0, _LLM_INFLIGHT - 1)

def get_inflight_count() -> int:
    return int(_LLM_INFLIGHT)
# === LLM block engine (advanced mode) ===
USE_LLM_BLOCK_ENGINE = os.environ.get("USE_LLM_BLOCK_ENGINE", "1") == "1"
_LLM_ENGINE = None
_LLM_DECODER = None
if USE_LLM_BLOCK_ENGINE:
    try:
        from llm_block_engine import CampGameEngine, llm_result_to_decision
        _LLM_ENGINE = CampGameEngine()
        _LLM_DECODER = llm_result_to_decision
        logger.info("LLM block engine enabled")
    except Exception:
        USE_LLM_BLOCK_ENGINE = False
        _LLM_ENGINE = None
        _LLM_DECODER = None
        logger.exception("LLM block engine disabled (import/init failed)")



async def on_error(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.exception("Unhandled exception while handling update: %s", update)


# === Загрузка конфигурации ===

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"), override=True)

ADMIN_IDS = set(int(x) for x in (os.environ.get('ADMIN_IDS','').split(',')) if x.strip().isdigit())

TG_TOKEN = os.environ.get("TG_TOKEN")
if not TG_TOKEN:
    raise SystemExit("TG_TOKEN not set in .env")

USE_OLLAMA = os.environ.get("USE_OLLAMA", "1") == "1"
AI_MODELS_FAST = [m.strip() for m in os.environ.get("AI_MODELS_FAST", "").split(",") if m.strip()]


# === Константы ===

QUESTION_ORDER = ["age_group", "place"]

DEFAULTS = {
    "props": "no",
    "quiet": "no",
    "contact_level": "normal",
}


# === Клавиатуры ===

def kb_age() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("6-8 (младшие)", callback_data="set:age_group:junior"),
            InlineKeyboardButton("9-13 (средние)", callback_data="set:age_group:middle"),
        ],
        [
            InlineKeyboardButton("14-17 (старшие)", callback_data="set:age_group:senior"),
        ],
        [InlineKeyboardButton("Отмена", callback_data="cancel")],
    ])


def kb_place() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Комната", callback_data="set:place:room"),
            InlineKeyboardButton("Зал", callback_data="set:place:hall"),
        ],
        [
            InlineKeyboardButton("Улица", callback_data="set:place:outdoor"),
            InlineKeyboardButton("Автобус", callback_data="set:place:bus"),
        ],
        [
            InlineKeyboardButton("Не важно", callback_data="set:place:any"),
        ],
        [
            InlineKeyboardButton("Пропустить", callback_data="skip:place"),
            InlineKeyboardButton("Отмена", callback_data="cancel"),
        ],
    ])

def kb_yes_no(slot: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Да", callback_data=f"set:{slot}:yes"),
            InlineKeyboardButton("Нет", callback_data=f"set:{slot}:no"),
        ],
        [InlineKeyboardButton("Отмена", callback_data="cancel")],
    ])


def get_question_keyboard(slot: str) -> InlineKeyboardMarkup:
    if slot == "age_group":
        return kb_age()
    if slot == "place":
        return kb_place()

    if slot in ("org_period_done", "tactile_done", "kids_acquainted", "names_known"):
        return kb_yes_no(slot)

    return InlineKeyboardMarkup([[InlineKeyboardButton("Отмена", callback_data="cancel")]])



async def _send_ai_prompt(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> None:
    """Отправляет prompt отдельным сообщением и сохраняет message_id для удаления."""
    try:
        pm = await context.bot.send_message(chat_id=chat_id, text=AI_DIALOG_PROMPT_TEXT)
        ad = context.user_data.get("ai_dialog") or {}
        ad["prompt_mid"] = pm.message_id
        context.user_data["ai_dialog"] = ad
    except Exception:
        logger.exception("AI prompt send failed")

def kb_result(chat_id: Optional[int] = None) -> InlineKeyboardMarkup:
    """Клавиатура под карточкой игры."""
    buttons = [
        [
            InlineKeyboardButton("Сменить игру", callback_data="next_game"),
            InlineKeyboardButton("Новая ситуация", callback_data="new"),
        ],
        [
            InlineKeyboardButton("🔁 Альтернативы", callback_data="show_alts"),
        ],
        [
            InlineKeyboardButton("Уникальный загон + ЯТ", callback_data="ai_hook"),
        ],
        [
            InlineKeyboardButton("✅ Уже играли", callback_data="played"),
            InlineKeyboardButton("🧹 Очистить историю", callback_data="played_clear"),
        ],
        [
            InlineKeyboardButton("Закрыть", callback_data="cancel"),
        ],
    ]

    # owner-only (в личке chat_id == user_id)
    if chat_id and (chat_id in ADMIN_IDS):
        buttons.insert(0, [InlineKeyboardButton("⚙️ Настройки", callback_data="owner|settings")])

    return InlineKeyboardMarkup(buttons)


def detect_requested_block(user_text: str) -> Optional[str]:
    """Если пользователь ЯВНО написал блок, возвращаем block_code (tactile/team/...)."""
    t = (user_text or '').lower().replace('ё','е')
    # не считаем запросом фразы вида 'потактилились/тактилка уже была'
    already = bool(re.search(r'потактили|тактилк\w*\s+уже|уже\s+тактилк', t))

    if re.search(r'\bтактил\w*\b|\bтактилк\w*\b', t) and not already:
        return 'tactile'
    if re.search(r'\bкомандообраз\w*\b|\bсплоч\w*\b|\bкоманда\b', t):
        return 'team'
    if re.search(r'\bлидер\w*\b|\bроли\b', t):
        return 'leader'
    if re.search(r'\bзакреплен\w*\b|\bимена\b|\bзапомнить\s+имена\b', t):
        return 'intro_fix'
    if re.search(r'\bзнакомств\w*\b', t):
        return 'intro'
    if re.search(r'\bуглуб\w*\b', t):
        return 'intro_deep'
    if re.search(r'\bмиксер\w*\b', t):
        return 'mixer'
    if re.search(r'\bвнимательност\w*\b|\bна\s+вниман\w*\b', t):
        return 'mixer_focus'
    if re.search(r'\bрозыгрыш\w*\b|\bпранк\w*\b|\bприкол\w*\b', t):
        return 'prank'
    if re.search(r'эмоционал\w*|снять\s+напряж|разрядк\w*|успокоить', t):
        return 'calm'
    if re.search(r'\bзал\b|\bактов\w*\b|\bсцена\b', t):
        return 'hall'
    if re.search(r'автобус\w*|\bв\s+автобус\w*\b', t):
        return 'bus'
    if re.search(r'сквозняк\w*', t):
        return 'drafts'
    return None

def get_current_game(context: ContextTypes.DEFAULT_TYPE) -> Optional[dict]:
    """Получает текущую игру из списка кандидатов."""
    candidates = context.user_data.get("candidates", [])
    if not candidates:
        return None
    idx = context.user_data.get("game_idx", 0) % len(candidates)
    return candidates[idx]


def pick_hook_for_game(game: dict, context: ContextTypes.DEFAULT_TYPE) -> Optional[dict]:
    """Выбирает хук для игры."""
    store = get_store()
    
    game_key = game.get("id") or game.get("title", "unknown")
    
    cache = context.user_data.setdefault("hook_cache", {})
    if game_key in cache:
        return cache[game_key]
    
    hook = store.get_hook_for_game(game)
    
    cache[game_key] = hook
    
    return hook


async def safe_edit(message, text: str, reply_markup=None):
    if reply_markup is None:
        reply_markup = kb_result()
    """Безопасное редактирование сообщения."""
    try:
        current_text = message.text or ""
        if current_text == text and message.reply_markup == reply_markup:
            return
        await message.edit_text(text, reply_markup=reply_markup)
    except Exception as e:
        if "Message is not modified" not in str(e):
            logger.warning(f"Failed to edit message: {e}")


def _block_plan_prefix(context: ContextTypes.DEFAULT_TYPE) -> str:
    """
    Показывает основной блок и альтернативы (если есть).
    Берёт:
      - context.user_data["block_hint"] (если есть)
      - slots["related_hints"] (если есть)
    """
    slots = context.user_data.get("slots") or {}
    if not isinstance(slots, dict):
        return ""

    block_hint = context.user_data.get("block_hint")
    if not block_hint:
        # вычислим и сохраним, чтобы было стабильно
        situation = (slots.get("_situation") or "").strip()
        if situation:
            try:
                block_hint = detect_block_hint(situation, slots)
                context.user_data["block_hint"] = block_hint
            except Exception:
                block_hint = None

    if not block_hint:
        return ""

    main = get_block_label(block_hint)
    alts = slots.get("related_hints") or []
    if not isinstance(alts, list):
        alts = []

    if alts:
        alt_labels = ", ".join(get_block_label(a) for a in alts[:3])
        return f"🎯 Подходит: {main}\n🔁 Альтернативы: {alt_labels}\n\n"
    return f"🎯 Подходит: {main}\n\n"

def next_missing_slot(slots: dict, answered: set) -> Optional[str]:
    """
    Возвращает следующий слот-вопрос или None.

    Логика:
    1) Если запрос очевидный (например calm) — не спрашиваем оргпериод.
    2) Если не очевидный — сначала спрашиваем org_period_done.
    3) Если org_period_done == no:
       tactile_done -> kids_acquainted -> names_known (по цепочке)
    4) Далее стандартные: age_group, place
    """

    situation = (slots.get("_situation") or "").lower()

    # --- AUTO_ORG_BY_DAY ---
    day_m = re.search(r"\b(\d{1,2})\s*[-]?\s*(?:й|ый|ой)?\s*д(?:ень|ня)\b", situation)
    if day_m:
        try:
            day_num = int(day_m.group(1))
        except Exception:
            day_num = None
        if day_num is not None and day_num >= 4:
            # считаем, что оргпериод уже прошёл, и НЕ спрашиваем org_period_done
            slots["org_period_done"] = "yes"


    # ------------- 1) явные цели (тут оргпериод не нужен) -------------
    # --- если в тексте указан день >= 4, оргпериод не спрашиваем ---
    day_m = re.search(r"\b(\d{1,2})\s*[-]?\s*(?:й|ый|ой)?\s*д(?:ень|ня)\b", situation)
    day_num = None
    if day_m:
        try:
            day_num = int(day_m.group(1))
        except Exception:
            day_num = None

    explicit_no_org = (day_num is not None and day_num >= 4) or any(x in situation for x in [
        "снять эмоциональное напряжение", "снять напряжение", "успокоить", "расслабить",
        "ждём", "ждем", "очеред", "перед сном", "свечк", "огонёк",
        "автобус",
    ])
    if not explicit_no_org:
        # ------------- 2) оргпериод -------------
        if "org_period_done" not in slots and "org_period_done" not in answered:
            return "org_period_done"

        # ------------- 3) ветка оргпериода (только если НЕ прошёл) -------------
        if slots.get("org_period_done") == "no":
            if "tactile_done" not in slots and "tactile_done" not in answered:
                return "tactile_done"

            # если тактилки НЕ было — дальше уже не спрашиваем знакомство/имена
            if slots.get("tactile_done") == "yes":
                if "kids_acquainted" not in slots and "kids_acquainted" not in answered:
                    return "kids_acquainted"

                # если познакомились — спрашиваем про имена
                if slots.get("kids_acquainted") == "yes":
                    if "names_known" not in slots and "names_known" not in answered:
                        return "names_known"

    # ------------- 4) стандартные вопросы -------------
    for k in QUESTION_ORDER:
        if k not in slots and k not in answered:
            return k
    return None



# === Рендеринг ===

async def render_game_message(context: ContextTypes.DEFAULT_TYPE) -> str:
    """Формирует текст сообщения с игрой."""
    game = get_current_game(context)
    
    if not game:
        return format_no_games_message()
    
    prefix = _block_plan_prefix(context)
    
    game_key = game.get("id") or game.get("title", "unknown")
    
    ai_cache = context.user_data.get("ai_hook_cache", {})
    ai_hook = ai_cache.get(game_key)
    
    if ai_hook:
        return prefix + format_game_message(
            game,
            zagon=ai_hook.get("zagon"),
            bright_point=ai_hook.get("bright_point"),
            is_ai_generated=True
        )
    
    local_hook = pick_hook_for_game(game, context)
    
    zagon = None
    bright_point = None
    
    if local_hook:
        zagon = local_hook.get("zagon")
        bright_point = local_hook.get("bright_point")
        if zagon or bright_point:
            logger.info(f"Found hook for game: {game.get('title')}")
    
    if not zagon:
        content = game.get("content", {})
        zagon = content.get("legend")
    
    return prefix + format_game_message(game, zagon=zagon, bright_point=bright_point)


# === Хэндлеры ===

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик /start."""
    context.user_data.clear()
    
    await update.message.reply_text(
        "Привет! Я помогу подобрать игру для лагеря.\n\n"
        "Опиши ситуацию одним сообщением, например:\n"
        "- Первый день, младший отряд, нужно познакомиться\n"
        "- Ждем у столовой, средний возраст, 5 минут\n"
        "- Дети подрались, нужно сплотить\n\n"
        "Я уточню детали кнопками и подберу игру!"
    )


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Текстовые сообщения: либо AI-диалог, либо LLM-движок (advanced), либо legacy."""
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()
    await audit_event("user_text", update=update, context=context, mode=context.user_data.get("mode"))
    if not text:
        return

    # =========================================================
    # AI-dialog (улучшение AI-загона/ЯТ) — редактируем только карточку
    # =========================================================
    ad = context.user_data.get("ai_dialog") or {}
    if ad.get("active"):
        user_req = text.strip()

        chat_id = context.user_data.get("card_chat_id") or update.effective_chat.id
        mid = context.user_data.get("card_message_id")


        # AI_PROMPT_SEPARATE_V1: удаляем предыдущее приглашение (чтобы не висело в чате)
        pmid = ad.get("prompt_mid")
        if pmid:
            try:
                await context.bot.delete_message(chat_id=chat_id, message_id=int(pmid))
            except Exception:
                pass
            ad["prompt_mid"] = None
            context.user_data["ai_dialog"] = ad
        # "готово" завершает диалог
        if user_req.lower() in ("готово", "готов", "done", "ок", "окей"):
            ad["active"] = False
            context.user_data["ai_dialog"] = ad

            game_key = ad.get("game_key")
            hook = (context.user_data.get("ai_hook_cache") or {}).get(game_key) if game_key else None

            base = await render_game_message(context)
            full = base

            if len(full) > 4096:
                full = full[:4093] + "..."

            if mid:
                await safe_edit_by_id(context.bot, chat_id, mid, full, reply_markup=kb_result())
            else:
                await update.effective_chat.send_message(full, reply_markup=kb_result())
            return

        # регенерация по пожеланию
        game = ad.get("game")
        if not game:
            ad["active"] = False
            context.user_data["ai_dialog"] = ad
            return

        slots = ad.get("slots") or (context.user_data.get("slots") or {})
        situation = ad.get("situation") or (slots.get("_situation") or context.user_data.get("situation") or "")
        game_key = ad.get("game_key") or (game.get("id") or game.get("title", "unknown"))

        avoid_z = ad.get("last_zagon") or ad.get("avoid_zagon") or ""
        avoid_b = ad.get("last_bright") or ad.get("avoid_bright") or ""
        turn = int(ad.get("turn") or 1) + 1

        # прогресс — редактируем карточку
        if mid:
            try:
                await safe_edit_by_id(context.bot, chat_id, mid, "⏳ Улучшаю загон и ЯТ…", reply_markup=kb_result())
            except Exception:
                pass

        hook = None
        try:
            hook_coro = generate_ai_hook(
                game=game,
                situation=situation,
                slots=slots,
                avoid_zagon=avoid_z,
                avoid_bright=avoid_b,
                user_request=user_req,
                turn=turn,
                models=AI_MODELS_FAST or None,
                max_attempts=2,
            )
            hook = await __import__("typing_indicator").run_with_typing(
                context.bot, chat_id, hook_coro, timeout=70.0
            )
        except Exception:
            logger.exception("ai_dialog regenerate failed")

        if not hook:
            base = await render_game_message(context)
            full = base + "\n\n❌ Не смог улучшить вариант. Попробуй иначе (например: «короче», «больше юмора», «как Гарри Поттер»)."
            if len(full) > 4096:
                full = full[:4093] + "..."
            if mid:
                await safe_edit_by_id(context.bot, chat_id, mid, full, reply_markup=kb_result())
            else:
                await update.effective_chat.send_message(full, reply_markup=kb_result())
            return

        # cache + state
        context.user_data.setdefault("ai_hook_cache", {})[game_key] = hook
        ad["last_zagon"] = hook.get("zagon", "") or ""
        ad["last_bright"] = hook.get("bright_point", "") or ""
        ad["turn"] = turn
        context.user_data["ai_dialog"] = ad

        base = await render_game_message(context)
        full = base
        if len(full) > 4096:
            full = full[:4093] + "..."

        if mid:
            await safe_edit_by_id(context.bot, chat_id, mid, full, reply_markup=kb_result())
        else:
            await update.effective_chat.send_message(full, reply_markup=kb_result())
        return

    # =========================================================
    # LLM flow (advanced mode) — продолжаем уточняющий диалог
    # =========================================================
    if context.user_data.get("llm_waiting"):
        # НЕ затираем исходную ситуацию, а добавляем ответ в общий контекст
        prev = (context.user_data.get("last_user_text")
                or context.user_data.get("situation")
                or (context.user_data.get("slots") or {}).get("_situation")
                or "")
        context.user_data["last_user_text"] = (prev + "\nОтвет: " + text).strip()
        await ask_or_show(update, context)
        return

    # =========================================================
    # New request start
    # =========================================================
    preserved_mode = context.user_data.get("mode")
    context.user_data.clear()
    if preserved_mode:
        context.user_data["mode"] = preserved_mode

    situation = text
    slots = normalize_slots(situation)
    slots["_situation"] = situation

    context.user_data["situation"] = situation
    context.user_data["slots"] = slots
    context.user_data["game_idx"] = 0
    context.user_data["answered_skips"] = set()
    context.user_data["hook_cache"] = {}
    context.user_data["ai_hook_cache"] = {}
    context.user_data["llm_session_id"] = None
    context.user_data["llm_waiting"] = False
    context.user_data["last_user_text"] = situation

    context.user_data["requested_block"] = None

    wait_msg = await update.effective_chat.send_message("⏳ Пожалуйста, подождите…")
    await audit_event("wait_shown", update=update, context=context)
    await ask_or_show(update, context, message_to_edit=wait_msg)
async def ask_or_show(update: Update, context: ContextTypes.DEFAULT_TYPE, message_to_edit=None):
    """LLM -> план блоков -> select_games -> карточка."""
    slots = context.user_data.get("slots", {}) or {}
    situation = context.user_data.get("situation", "") or slots.get("_situation", "")
    mode = context.user_data.get("mode") or "advanced"

    # advanced + LLM engine
    if mode == "advanced" and USE_LLM_BLOCK_ENGINE and _LLM_ENGINE and _LLM_DECODER:
        user_text = context.user_data.get("last_user_text") or situation
        session_id = context.user_data.get("llm_session_id")

        resp = await run_heavy_queued(_LLM_ENGINE.start(user_text, session_id=session_id), message_to_edit=message_to_edit, queue_label='Подбираю игру')
        context.user_data["llm_session_id"] = resp.get("session_id")

        if resp.get("type") == "questions":
            context.user_data["llm_waiting"] = True
            qs = resp.get("questions") or []
            msg = "Нужны уточнения:\n" + "\n".join([f"{i+1}) {q}" for i, q in enumerate(qs[:3])])
            await update.effective_chat.send_message(msg)
            return

        context.user_data["llm_waiting"] = False

        block_hint, patch = _LLM_DECODER(resp)

        # requested_block from LLM (explicit user request)
        try:
            context.user_data["requested_block"] = (patch or {}).pop("requested_block", None)
        except Exception:
            context.user_data["requested_block"] = None

        # merge patch -> slots
        excludes = set(slots.get("exclude_blocks") or [])
        excludes.update(patch.get("exclude_blocks") or [])
        slots["exclude_blocks"] = sorted(excludes)

        rh = []
        for b in (slots.get("related_hints") or []):
            if b and b not in rh and b not in excludes:
                rh.append(b)
        for b in (patch.get("related_hints") or []):
            if b and b not in rh and b not in excludes:
                rh.append(b)
        slots["related_hints"] = rh[:6]

        for k, v in (patch or {}).items():
            if k in ("exclude_blocks", "related_hints"):
                continue
            if v is None:
                continue
            slots[k] = v

        context.user_data["slots"] = slots

        if not block_hint:
            block_hint = detect_block_hint(situation, slots)
        context.user_data["block_hint"] = block_hint


        # --- confirm if user explicitly asked another block ---
        full_req_text = "\n".join([
            (context.user_data.get("situation") or ""),
            (context.user_data.get("last_user_text") or ""),
            (slots.get("_situation") or ""),
        ]).strip()
        req_block = context.user_data.get("requested_block") or detect_requested_block(full_req_text)
        excl = set(slots.get('exclude_blocks') or [])

        if req_block and req_block != block_hint:
            context.user_data['pending_block_confirm'] = {
                'requested': req_block,
                'recommended': block_hint,
            }

            warn = ""
            if req_block in excl:
                warn = "\n⚠️ По текущим ограничениям этот блок отмечен как нежелательный, но ты можешь выбрать вручную."

            msg = (
                f'Ты указал блок: {get_block_label(req_block)}\n'
                f'По методике сейчас лучше: {get_block_label(block_hint)}'
                + warn
                + '\n\nВыбери вариант:'
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton(f'✅ Оставить: {get_block_label(req_block)}', callback_data=f'confirm_block:{req_block}')],
                [InlineKeyboardButton(f'🎯 Рекомендовано: {get_block_label(block_hint)}', callback_data=f'confirm_block:{block_hint}')],
                [InlineKeyboardButton('🔁 Альтернативы', callback_data='show_alts')],
                [InlineKeyboardButton('❌ Отмена', callback_data='cancel')],
            ])
            if message_to_edit:
                await safe_edit(message_to_edit, msg, reply_markup=kb)
            else:
                await update.effective_chat.send_message(msg, reply_markup=kb)
            return

        candidates = select_games(situation, slots, top_k=12, block_hint=block_hint)

        uid = update.effective_user.id
        played = get_played_set(uid)
        if played:
            candidates = [g for g in candidates if (g.get("id") or g.get("title", "unknown")) not in played]

        context.user_data["candidates"] = candidates
        context.user_data["game_idx"] = 0
        context.user_data["hook_cache"] = {}

        text_out = await render_game_message(context)

        if message_to_edit:
            await safe_edit(message_to_edit, text_out, reply_markup=kb_result())
            context.user_data["card_chat_id"] = message_to_edit.chat_id
            context.user_data["card_message_id"] = message_to_edit.message_id
        else:
            msg = await update.effective_chat.send_message(text_out, reply_markup=kb_result())
            context.user_data["card_chat_id"] = msg.chat_id
            context.user_data["card_message_id"] = msg.message_id
        return

    # legacy fallback (если LLM выключен)
    answered = context.user_data.get("answered_skips", set())
    missing = next_missing_slot(slots, answered)

    if missing:
        context.user_data["expecting"] = missing
        text_q = format_question(missing)
        kb = get_question_keyboard(missing)
        if message_to_edit:
            await safe_edit(message_to_edit, text_q, reply_markup=kb)
        else:
            msg = await update.effective_chat.send_message(text_q, reply_markup=kb)
            context.user_data["last_message_id"] = msg.message_id
        return

    context.user_data["expecting"] = None
    block_hint = detect_block_hint(situation, slots)
    context.user_data["block_hint"] = block_hint

    candidates = select_games(situation, slots, top_k=12, block_hint=block_hint)
    uid = update.effective_user.id
    played = get_played_set(uid)
    if played:
        candidates = [g for g in candidates if (g.get("id") or g.get("title", "unknown")) not in played]

    context.user_data["candidates"] = candidates
    context.user_data["game_idx"] = 0
    context.user_data["hook_cache"] = {}

    text_out = await render_game_message(context)
    if message_to_edit:
        await safe_edit(message_to_edit, text_out, reply_markup=kb_result())
        context.user_data["card_chat_id"] = message_to_edit.chat_id
        context.user_data["card_message_id"] = message_to_edit.message_id
    else:
        msg = await update.effective_chat.send_message(text_out, reply_markup=kb_result())
        context.user_data["card_chat_id"] = msg.chat_id
        context.user_data["card_message_id"] = msg.message_id

async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик callback-кнопок."""
    query = update.callback_query
    data = query.data
    logger.info("CB data=%s", data)

    # --- admin export button ---
    if data == 'admin|export_me':
        uid = update.effective_user.id if update.effective_user else None
        if (not uid) or (uid not in ADMIN_IDS):
            try:
                await query.answer('⛔ Нет доступа', show_alert=True)
            except Exception:
                pass
            return
        path = Path(__file__).resolve().parent / 'logs' / 'users' / f"{uid}.jsonl"
        if not path.exists():
            await query.message.reply_text('Логов пока нет. Напиши пару сообщений боту и попробуй снова.')
            return
        raw = path.read_text(encoding='utf-8', errors='ignore').splitlines()[-2000:]
        out = []
        for ln in raw:
            ln = ln.strip()
            if not ln: continue
            try:
                rec = json.loads(ln)
            except Exception:
                continue
            ts = rec.get('ts')
            try:
                t = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(float(ts)))
            except Exception:
                t = str(ts)
            ev = rec.get('event')
            text = (rec.get('text') or '').replace('\n',' ').strip()
            cb = rec.get('callback_data')
            parts = [f'[{t}]', f'event={ev}']
            if cb: parts.append(f'cb={cb}')
            if text: parts.append(f'text={text}')
            out.append(' | '.join(parts))
        content = '\n'.join(out) + '\n'
        bio = io.BytesIO(content.encode('utf-8', errors='ignore'))
        bio.name = f'my_logs_{uid}.txt'
        await query.message.reply_document(document=InputFile(bio), caption=f'Твои логи (последние {len(out)} событий)')
        return

    try:
        await query.answer()
    except BadRequest as e:
        # после рестартов/кликов по старым кнопкам Telegram может ругаться
        if 'Query is too old' in str(e) or 'timeout' in str(e):
            pass
        else:
            raise
    except TelegramError:
        pass

    # --- handle slot buttons ---
    if data.startswith("confirm_block:"):
        chosen = data.split(":", 1)[1].strip()
        context.user_data["block_hint"] = chosen
        context.user_data.pop("pending_block_confirm", None)

        slots = context.user_data.get("slots") or {}
        situation = (slots.get("_situation") or context.user_data.get("situation") or "")
        context.user_data["candidates"] = select_games(situation, slots, top_k=12, block_hint=chosen)
        context.user_data["game_idx"] = 0

        # сбросим ai_hook, чтобы не путался
        try:
            context.user_data.setdefault("ai_hook_cache", {}).clear()
        except Exception:
            pass

        await query.answer("Ок", show_alert=False)
        await safe_edit(query.message, await render_game_message(context), reply_markup=kb_result())
        return

    if data.startswith("set:"):
        try:
            _, slot, value = data.split(':', 2)
        except ValueError:
            await query.message.reply_text('Ошибка кнопки (set)')
            return
        slots = context.user_data.get('slots') or {}
        slots[slot] = value
        context.user_data['slots'] = slots
        context.user_data['expecting'] = None
        logger.info('SET slot=%s value=%s', slot, value)
        await ask_or_show(update, context, message_to_edit=query.message)
        return

    if data.startswith("skip:"):
        slot = data.split(':', 1)[1]
        answered = context.user_data.get('answered_skips')
        if not isinstance(answered, set):
            answered = set(answered or [])
        answered.add(slot)
        context.user_data['answered_skips'] = answered
        context.user_data['expecting'] = None
        logger.info('SKIP slot=%s', slot)
        await ask_or_show(update, context, message_to_edit=query.message)
        return

    if data == "cancel":
        context.user_data.clear()
        await safe_edit(query.message, "Отменено. Напиши новую ситуацию.")
        return
    
    if data == "new":
        context.user_data.clear()
        await safe_edit(query.message, "Напиши новую ситуацию одним сообщением.")
        return
    
    if data == "next_game":
        candidates = context.user_data.get("candidates", [])
        if not candidates:
            await query.answer("Сначала опиши ситуацию.", show_alert=True)
            return
        
        context.user_data["game_idx"] = (
            context.user_data.get("game_idx", 0) + 1
        ) % len(candidates)
        
        text = await render_game_message(context)
        await safe_edit(query.message, text, reply_markup=kb_result())
        return
    
    if data == "played":
        game = get_current_game(context)
        if not game:
            await query.answer("Нет игры", show_alert=True)
            return
        uid = update.effective_user.id
        gid = game.get("id") or game.get("title", "unknown")
        mark_played(uid, gid)
        # Убираем игру из текущих кандидатов, чтобы сразу не предлагалась снова
        context.user_data["candidates"] = [
            g for g in context.user_data.get("candidates", [])
            if (g.get("id") or g.get("title", "unknown")) != gid
        ]
        context.user_data["game_idx"] = 0
        await query.answer("Ок, отметил: уже играли")
        await safe_edit(query.message, await render_game_message(context), reply_markup=kb_result())
        return

    if data == "played_clear":
        uid = update.effective_user.id
        clear_played_set(uid)
        await query.answer("История сыгранных очищена", show_alert=True)
        return

    if data == "show_alts":
        slots = context.user_data.get("slots") or {}
        alts = slots.get("related_hints") or []
        if not alts:
            await query.answer("Альтернатив нет", show_alert=True)
            return
        buttons = [[InlineKeyboardButton(get_block_label(a), callback_data=f"set_block:{a}")] for a in alts[:6]]
        buttons.append([InlineKeyboardButton("⬅️ Назад к игре", callback_data="back_to_game")])
        await safe_edit(query.message, "Выбери альтернативный блок:", reply_markup=InlineKeyboardMarkup(buttons))
        return

    if data.startswith("set_block:"):
        new_block = data.split(":", 1)[1]
        context.user_data["block_hint"] = new_block
        # пересчитываем кандидатов под новый блок
        slots = context.user_data.get("slots") or {}
        situation = (slots.get("_situation") or "")
        context.user_data["candidates"] = select_games(situation, slots, block_hint=new_block)
        context.user_data["game_idx"] = 0
        # сбросим ai_hook для прошлой игры, чтобы не путался
        context.user_data.setdefault("ai_hook_cache", {}).clear()
        await query.answer("Ок", show_alert=False)
        await safe_edit(query.message, await render_game_message(context), reply_markup=kb_result())
        return

    if data == "back_to_game":
        await safe_edit(query.message, await render_game_message(context), reply_markup=kb_result())
        return

    if data == "ai_hook":
        if not USE_OLLAMA:
            await query.answer('ИИ отключен', show_alert=True)
            return

        game = get_current_game(context)
        if not game:
            await query.answer('Нет игры', show_alert=True)
            return

        await query.answer('Генерирую…', show_alert=False)

        slots = context.user_data.get('slots') or {}
        situation = (slots.get('_situation') or context.user_data.get('situation') or '')
        game_key = game.get('id') or game.get('title', 'unknown')
        chat_id = query.message.chat_id

        # ВАЖНО: не убираем клавиатуру, чтобы кнопки не 'умирали'
        try:
            await safe_edit(query.message, '⏳ Пожалуйста, подождите… Генерирую уникальный загон и ЯТ…', reply_markup=kb_result())
        except Exception:
            pass

        # avoid: избегаем повторов относительно последнего AI (если был)
        prev_ai = (context.user_data.get('ai_hook_cache') or {}).get(game_key) or {}
        if prev_ai:
            avoid_zagon = prev_ai.get('zagon','') or ''
            avoid_bp = prev_ai.get('bright_point','') or ''
        else:
            local_hook = pick_hook_for_game(game, context) or {}
            avoid_zagon = (local_hook.get('zagon') or '')
            avoid_bp = (local_hook.get('bright_point') or '')

        hook = None
        try:
            hook_coro = generate_ai_hook(
                game=game,
                situation=situation,
                slots=slots,
                avoid_zagon=avoid_zagon,
                avoid_bright=avoid_bp,
                models=AI_MODELS_FAST or None,
                max_attempts=2,
            )
            hook = await __import__('typing_indicator').run_with_typing(
                context.bot, chat_id, hook_coro, timeout=70.0
            )
        except Exception:
            logger.exception('ai_hook failed')

        if not hook:
            # восстановить карточку + кнопки
            try:
                await safe_edit(query.message, await render_game_message(context) + '\n\n❌ ИИ не смог сгенерировать вариант. Попробуй ещё раз.', reply_markup=kb_result())
            except Exception:
                pass
            return



        # AI_DIALOG_AFTER_FIRST_HOOK

        # включаем внутренний диалог правок после первого AI hook

        try:

            from ollama_ai_hooks import sanitize_zagon, sanitize_bright_point

            hook["zagon"] = sanitize_zagon(hook.get("zagon", ""))

            hook["bright_point"] = sanitize_bright_point(hook.get("bright_point", ""), one_flashlight=True)

        except Exception:

            pass


        # cache (чтобы render_game_message увидел ai_hook)

        context.user_data.setdefault("ai_hook_cache", {})[game_key] = hook


        # какую карточку дальше редактировать

        context.user_data["card_chat_id"] = chat_id

        context.user_data["card_message_id"] = query.message.message_id


        # включаем режим диалога: следующее сообщение пользователя = пожелание

        context.user_data["ai_dialog"] = {

            "active": True,

            "game": game,

            "game_key": game_key,

            "slots": slots,

            "situation": situation,

            "last_zagon": hook.get("zagon", "") or "",

            "last_bright": hook.get("bright_point", "") or "",

            "turn": 1,

        }


        base = await render_game_message(context)
        full = base
        if len(full) > 4096:

            full = full[:4093] + "..."


        await safe_edit(query.message, full, reply_markup=kb_result(chat_id))

        await _send_ai_prompt(context, chat_id)

        return
        # AI_PROMPT_SEPARATE_V1: prompt отдельным сообщением (после первого ai_hook)

        try:

            pm = await context.bot.send_message(chat_id=chat_id, text=AI_DIALOG_PROMPT_TEXT)

            # сохраним id prompt-сообщения, чтобы удалить при следующем ответе

            ad = context.user_data.get("ai_dialog") or {}

            ad["prompt_mid"] = pm.message_id

            context.user_data["ai_dialog"] = ad

        except Exception:

            pass

def build_application() -> Application:
    application = Application.builder().token(TG_TOKEN).build()

    # --- subscription guard (must be first) ---
    try:
        import subscription_guard
        subscription_guard.register_handlers(application)
        logger.info("subscription guard registered")
    except Exception:
        logger.exception("Failed to register subscription guard")

    # mode menu
    try:
        import mode_menu
        if hasattr(mode_menu, "register_handlers"):
            mode_menu.register_handlers(application)
            logger.info("mode_menu handlers registered")
        elif hasattr(mode_menu, "register_mode_menu_handlers"):
            mode_menu.register_mode_menu_handlers(application)
            logger.info("mode_menu handlers registered (register_mode_menu_handlers)")
    except Exception:
        logger.exception("Failed to register mode_menu")

    # simple mode (library)
    try:
        import simple_mode
        if hasattr(simple_mode, "register_simple_mode_handlers"):
            simple_mode.register_simple_mode_handlers(application)
            logger.info("simple_mode handlers registered")
    except Exception:
        logger.exception("Failed to register simple_mode")

        # admin tools (export txt, etc.)
        try:
            import admin_tools
            admin_tools.register_handlers(application)
            logger.info("admin_tools handlers registered")
        except Exception:
            logger.exception("Failed to register admin_tools")


        # admin export tools
        try:
            import admin_export
            admin_export.register_handlers(application)
            logger.info("admin_export handlers registered")
        except Exception:
            logger.exception("Failed to register admin_export")


    # core handlers (advanced mode)
    if "cmd_start" in globals():
        application.add_handler(CommandHandler("start", globals()["cmd_start"]))

    # ВАЖНО: не ловим db|... (их обработает simple_mode своим CallbackQueryHandler)
    application.add_handler(CallbackQueryHandler(on_callback, pattern=r"^(?!db\|)"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))

    # error handler если есть
    if "on_error" in globals():
        try:
            application.add_error_handler(globals()["on_error"])
        except Exception:
            pass

    return application


def main():
    app = build_application()
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
