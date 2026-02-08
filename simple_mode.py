from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

CB = "db"  # callback_data prefix

PAGE_SIZE_GAMES = 12

# Возраст: порядок сортировки
AGE_ORDER = ["junior", "middle", "senior", "any"]
AGE_RU = {
    "junior": "младшие",
    "middle": "средние",
    "senior": "старшие",
    "any": "любой возраст",
}
AGE_SHORT = {
    "junior": "мл",
    "middle": "ср",
    "senior": "ст",
    "any": "любой",
}

# Фильтры (индексы используем в callback_data)
FILTERS = [
    ("all", "Все"),
    ("junior", "Только мл"),
    ("middle", "Только ср"),
    ("senior", "Только ст"),
    ("any", "Только любой"),
]
FILTER_TO_CODE = {k: k for k, _ in FILTERS}

# ---- Меню в нужном порядке ----
# node_type: "block" (открывает игры) или "menu" (внутреннее меню)
MENU = [
    ("tactile", "Игры на тактильный контакт", "block"),
    ("acq", "Игры на знакомство", "menu"),
    ("team", "Игры на командообразование", "block"),
    ("leader", "Игры на выявление лидера", "block"),
    ("mixer", "Игры “Миксеры”", "block"),
    ("mixer_attention", "Миксеры на внимательность", "block"),
    ("mixer_pranks", "Миксеры-розыгрыши", "block"),
    ("relief", "Игры на снятие эмоционального напряжения", "block"),
    ("hall", "Игры с залом", "block"),
    ("bus", "Игры в автобусе", "block"),
    ("drafts", "Сквозняки", "block"),
]

ACQ_SUBMENU = [
    ("acq_primary", "Игры на первичное знакомство"),
    ("acq_fix", "Игры на закрепление знакомства"),
    ("acq_deep", "Игры на углубление знакомства"),
]


# -------------------- DATA INDEX --------------------

@dataclass(frozen=True)
class Index:
    games_by_block: dict[str, list[dict[str, Any]]]


_CACHE: Index | None = None


def _data_path() -> Path:
    return Path(__file__).resolve().parent / "data" / "games.json"


def _norm(s: str) -> str:
    s = (s or "").lower()
    s = s.replace("“", '"').replace("”", '"').replace("ё", "е")
    s = re.sub(r"[^\w\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _classify_block(original_block: str) -> str | None:
    """
    Пытаемся жёстко разложить по нужным блокам.
    Работает даже если в исходнике точки/кавычки/разный регистр.
    """
    b = _norm(original_block)

    # знакомство (подблоки)
    if "первич" in b and "знаком" in b:
        return "acq_primary"
    if "закреп" in b and "знаком" in b:
        return "acq_fix"
    if "углуб" in b and "знаком" in b:
        return "acq_deep"

    # тактилка
    if "тактил" in b:
        return "tactile"

    # командообразование
    if "команд" in b:
        return "team"

    # лидер
    if "лидер" in b or "выявлен" in b:
        return "leader"

    # миксеры
    if "миксер" in b and ("вниматель" in b or "вниман" in b):
        return "mixer_attention"
    if "миксер" in b and ("розыг" in b or "пранк" in b):
        return "mixer_pranks"
    if "миксер" in b:
        return "mixer"

    # снятие напряжения
    if "напряж" in b or "снятие эмоцион" in b:
        return "relief"

    # зал/автобус/сквозняки
    if "зал" in b:
        return "hall"
    if "автобус" in b:
        return "bus"
    if "сквозня" in b:
        return "drafts"

    # если просто "знакомство" без подблока — можно кинуть в первичное
    if "знаком" in b:
        return "acq_primary"

    return None


def _load_index() -> Index:
    global _CACHE
    if _CACHE is not None:
        return _CACHE

    games = json.loads(_data_path().read_text(encoding="utf-8"))

    games_by_block: dict[str, list[dict[str, Any]]] = {key: [] for key, _, t in MENU if t == "block"}
    # подблоки знакомства
    for k, _ in ACQ_SUBMENU:
        games_by_block[k] = []

    for g in games:
        ob = g.get("original_block", "")
        blk = _classify_block(ob)
        if blk and blk in games_by_block:
            games_by_block[blk].append(g)

    _CACHE = Index(games_by_block=games_by_block)
    return _CACHE


# -------------------- AGE / SORT / FILTER --------------------

def _age_codes(g: dict[str, Any]) -> list[str]:
    a = (g.get("logistics") or {}).get("age_suitability")

    # Встречаются варианты: ["junior","middle"], "junior", None
    if isinstance(a, str):
        a = [a]
    if not isinstance(a, list):
        a = ["any"]

    out = []
    for x in a:
        if not isinstance(x, str):
            continue
        x = x.strip().lower()
        if x in AGE_RU:
            out.append(x)

    if not out:
        out = ["any"]

    # сортируем по AGE_ORDER и убираем дубли
    out = sorted(set(out), key=lambda z: AGE_ORDER.index(z) if z in AGE_ORDER else 999)
    return out


def _age_sort_key(g: dict[str, Any]) -> int:
    codes = _age_codes(g)
    # минимальный возраст как ключ сортировки
    return min(AGE_ORDER.index(c) for c in codes if c in AGE_ORDER)


def _age_label_short(g: dict[str, Any]) -> str:
    codes = _age_codes(g)
    if len(codes) == 1:
        return AGE_SHORT.get(codes[0], "любой")
    # пример: мл/ср
    return "/".join(AGE_SHORT.get(c, c) for c in codes)


def _filter_game(g: dict[str, Any], age_filter: str) -> bool:
    if age_filter == "all":
        return True
    codes = _age_codes(g)
    return age_filter in codes


# -------------------- PRETTY META --------------------

def _fmt_age(g: dict[str, Any]) -> str:
    codes = _age_codes(g)
    if codes == ["any"]:
        return "любой возраст"
    return ", ".join(AGE_RU.get(c, c) for c in codes)


def _fmt_duration(g: dict[str, Any]) -> str:
    d = (g.get("logistics") or {}).get("duration_minutes")
    if d is None:
        return ""
    if isinstance(d, (int, float)):
        return f"{int(d)} мин"
    if isinstance(d, dict):
        mn = d.get("min")
        mx = d.get("max")
        avg = d.get("avg")
        # если есть min/max
        if isinstance(mn, (int, float)) and isinstance(mx, (int, float)) and int(mn) != int(mx):
            return f"{int(mn)}–{int(mx)} мин"
        if isinstance(avg, (int, float)):
            return f"≈{int(avg)} мин"
        if isinstance(mn, (int, float)):
            return f"от {int(mn)} мин"
        if isinstance(mx, (int, float)):
            return f"до {int(mx)} мин"
    return ""


def _fmt_participants(g: dict[str, Any]) -> str:
    p = (g.get("logistics") or {}).get("participants")
    if p is None:
        return ""
    if isinstance(p, (int, float)):
        return str(int(p))
    if isinstance(p, dict):
        mn = p.get("min")
        mx = p.get("max")
        opt = p.get("optimal")
        parts = []
        if isinstance(mn, (int, float)) and isinstance(mx, (int, float)):
            if int(mn) == int(mx):
                parts.append(f"{int(mn)}")
            else:
                parts.append(f"{int(mn)}–{int(mx)}")
        elif isinstance(mn, (int, float)):
            parts.append(f"от {int(mn)}")
        elif isinstance(mx, (int, float)):
            parts.append(f"до {int(mx)}")
        if isinstance(opt, (int, float)):
            parts.append(f"опт. {int(opt)}")
        return ", ".join(parts)
    return ""


def _fmt_props(g: dict[str, Any]) -> str:
    props = (g.get("logistics") or {}).get("props")
    if props is None:
        return ""
    # варианты: строка/список/словарь
    if isinstance(props, str):
        return props.strip()
    if isinstance(props, list):
        items = [str(x).strip() for x in props if str(x).strip()]
        return ", ".join(items) if items else "не требуется"
    if isinstance(props, dict):
        req = props.get("required")
        lst = props.get("list", [])
        items = [str(x).strip() for x in (lst if isinstance(lst, list) else []) if str(x).strip()]
        if items:
            return ", ".join(items)
        if req is False:
            return "не требуется"
        if req is True:
            return "нужен (уточнить)"
    return ""


def _safe_get(d: dict[str, Any], path: list[str]) -> str:
    cur: Any = d
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return ""
        cur = cur[p]
    return cur if isinstance(cur, str) else ""


def format_game_card(g: dict[str, Any], block_title: str) -> str:
    """
    Одна большая карточка без разбиения на "загон/правила".
    Собираем всё в единое описание.
    """
    title = g.get("title", "Без названия")

    legend = _safe_get(g, ["content", "legend"])
    short_desc = _safe_get(g, ["content", "short_description"])
    setup = _safe_get(g, ["content", "rules_structure", "setup"])
    steps = _safe_get(g, ["content", "rules_structure", "steps"])
    win = _safe_get(g, ["content", "rules_structure", "win_condition"])
    variations = _safe_get(g, ["content", "variations"])
    notes = _safe_get(g, ["content", "notes"])

    # красивая мета-информация
    age = _fmt_age(g)
    dur = _fmt_duration(g)
    part = _fmt_participants(g)
    props = _fmt_props(g)

    header: list[str] = []
    header.append(f"🎲 {title}")
    header.append(f"🧩 {block_title}")

    meta = []
    if age:
        meta.append(f"👦 Возраст: {age}")
    if dur:
        meta.append(f"⏱ Длительность: {dur}")
    if part:
        meta.append(f"👥 Участники: {part}")
    if props:
        meta.append(f"🎒 Реквизит: {props}")

    if meta:
        header.append(" • ".join(meta))

    # единое описание (без секций)
    parts: list[str] = []
    for t in (short_desc, legend, setup, steps, win, variations, notes):
        if t and t.strip():
            parts.append(t.strip())

    description = "\n\n".join(parts).strip() if parts else "(Описание отсутствует в базе.)"

    return ("\n".join(header) + "\n\n" + "📄 Описание игры:\n" + description).strip()


def _split_text(text: str, limit: int = 4000) -> list[str]:
    text = (text or "").strip()
    if len(text) <= limit:
        return [text] if text else ["(пусто)"]
    chunks: list[str] = []
    while text:
        if len(text) <= limit:
            chunks.append(text)
            break
        cut = text.rfind("\n", 0, limit)
        if cut < 120:
            cut = limit
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return chunks


# -------------------- CALLBACK DATA --------------------
# Форматы:
# db|home
# db|acq
# db|list|<block_key>|<page>|<filter>
# db|card|<block_key>|<page>|<filter>|<idx>
# db|close


def _cb(*parts: str | int) -> str:
    return "|".join([CB, *[str(p) for p in parts]])


# -------------------- KEYBOARDS --------------------

def kb_home() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for key, title, t in MENU:
        if t == "menu":  # знакомство
            rows.append([InlineKeyboardButton(title, callback_data=_cb("acq"))])
        else:
            rows.append([InlineKeyboardButton(title, callback_data=_cb("list", key, 0, "all"))])
    rows.append([InlineKeyboardButton("❌ Закрыть", callback_data=_cb("close"))])
    return InlineKeyboardMarkup(rows)


def kb_acq() -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for key, title in ACQ_SUBMENU:
        rows.append([InlineKeyboardButton(title, callback_data=_cb("list", key, 0, "all"))])
    rows.append([InlineKeyboardButton("🔙 Назад", callback_data=_cb("home"))])
    return InlineKeyboardMarkup(rows)


def kb_filters(block_key: str, page: int, active: str) -> list[list[InlineKeyboardButton]]:
    # делаем красиво 3 + 2
    btns = []
    for k, label in FILTERS:
        text = f"✅ {label}" if k == active else label
        btns.append(InlineKeyboardButton(text, callback_data=_cb("list", block_key, 0, k)))

    return [btns[:3], btns[3:]]


def kb_list(block_key: str, page: int, age_filter: str) -> InlineKeyboardMarkup:
    idx = _load_index()
    games = idx.games_by_block.get(block_key, [])

    # фильтр
    filtered = [g for g in games if _filter_game(g, age_filter)]

    # сортировка: по возрасту (мл->ср->ст->любой), потом по названию
    filtered.sort(key=lambda g: (_age_sort_key(g), (g.get("title") or "").lower()))

    total_pages = max(1, (len(filtered) - 1) // PAGE_SIZE_GAMES + 1)
    page = max(0, min(int(page), total_pages - 1))

    start = page * PAGE_SIZE_GAMES
    end = start + PAGE_SIZE_GAMES
    page_games = filtered[start:end]

    rows: list[list[InlineKeyboardButton]] = []

    for i, g in enumerate(page_games, start=start):
        title = g.get("title", "Без названия")
        age_tag = _age_label_short(g)
        rows.append([InlineKeyboardButton(f"[{age_tag}] {title}", callback_data=_cb("card", block_key, page, age_filter, i))])

    # пагинация
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=_cb("list", block_key, page - 1, age_filter)))
    nav.append(InlineKeyboardButton(f"{page+1}/{total_pages}", callback_data=_cb("noop")))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("➡️", callback_data=_cb("list", block_key, page + 1, age_filter)))
    rows.append(nav)

    # фильтры
    rows.extend(kb_filters(block_key, page, age_filter))

    # назад
    if block_key.startswith("acq_"):
        rows.append([InlineKeyboardButton("🔙 К знакомству", callback_data=_cb("acq"))])
    else:
        rows.append([InlineKeyboardButton("🔙 В меню", callback_data=_cb("home"))])

    return InlineKeyboardMarkup(rows)


def kb_card(block_key: str, page: int, age_filter: str, idx_in_list: int) -> InlineKeyboardMarkup:
    idx = _load_index()
    games = idx.games_by_block.get(block_key, [])
    filtered = [g for g in games if _filter_game(g, age_filter)]
    filtered.sort(key=lambda g: (_age_sort_key(g), (g.get("title") or "").lower()))

    prev_btn = None
    next_btn = None
    if idx_in_list > 0:
        prev_btn = InlineKeyboardButton("⬅️ Пред.", callback_data=_cb("card", block_key, page, age_filter, idx_in_list - 1))
    if idx_in_list + 1 < len(filtered):
        next_btn = InlineKeyboardButton("➡️ След.", callback_data=_cb("card", block_key, page, age_filter, idx_in_list + 1))

    rows: list[list[InlineKeyboardButton]] = []
    row = []
    if prev_btn:
        row.append(prev_btn)
    if next_btn:
        row.append(next_btn)
    if row:
        rows.append(row)

    rows.append([InlineKeyboardButton("🔙 К списку", callback_data=_cb("list", block_key, page, age_filter))])

    if block_key.startswith("acq_"):
        rows.append([InlineKeyboardButton("🔙 К знакомству", callback_data=_cb("acq"))])
    else:
        rows.append([InlineKeyboardButton("🔙 В меню", callback_data=_cb("home"))])

    return InlineKeyboardMarkup(rows)


def _block_title(block_key: str) -> str:
    # основное меню
    for k, title, t in MENU:
        if k == block_key and t == "block":
            return title
    # знакомство подменю
    for k, title in ACQ_SUBMENU:
        if k == block_key:
            return title
    return block_key


# -------------------- HANDLERS --------------------

async def db_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.message:
        await update.message.reply_text("📚 База игр — выбери раздел:", reply_markup=kb_home())


async def db_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return

    await q.answer()

    if not q.data.startswith(CB + "|"):
        return

    parts = q.data.split("|")
    action = parts[1] if len(parts) > 1 else ""

    if action == "noop":
        return

    if action == "close":
        try:
            await q.message.delete()
        except Exception:
            pass
        return

    if action == "home":
        await q.message.edit_text("📚 База игр — выбери раздел:", reply_markup=kb_home())
        return

    if action == "acq":
        await q.message.edit_text("🤝 Игры на знакомство — выбери подпункт:", reply_markup=kb_acq())
        return

    if action == "list":
        block_key = parts[2]
        page = int(parts[3])
        age_filter = parts[4]
        title = _block_title(block_key)

        # покажем сколько игр найдено (после фильтра)
        idx = _load_index()
        games = idx.games_by_block.get(block_key, [])
        filtered = [g for g in games if _filter_game(g, age_filter)]
        count = len(filtered)

        await q.message.edit_text(
            f"🧩 {title}\n"
            f"🔎 Фильтр: {dict(FILTERS).get(age_filter, age_filter)}\n"
            f"🎮 Игр: {count}\n\n"
            "Выбери игру:",
            reply_markup=kb_list(block_key, page, age_filter),
        )
        return

    if action == "card":
        block_key = parts[2]
        page = int(parts[3])
        age_filter = parts[4]
        idx_in_list = int(parts[5])

        idx = _load_index()
        games = idx.games_by_block.get(block_key, [])
        filtered = [g for g in games if _filter_game(g, age_filter)]
        filtered.sort(key=lambda g: (_age_sort_key(g), (g.get("title") or "").lower()))

        if not (0 <= idx_in_list < len(filtered)):
            await q.message.edit_text("Игра не найдена (возможно база обновилась).")
            return

        g = filtered[idx_in_list]
        title = _block_title(block_key)
        card = format_game_card(g, title)
        chunks = _split_text(card)

        await q.message.edit_text(chunks[0], reply_markup=kb_card(block_key, page, age_filter, idx_in_list))
        for extra in chunks[1:]:
            await q.message.reply_text(extra)
        return


def register_simple_mode_handlers(app: Application) -> None:
    # Команды на всякий случай
    app.add_handler(CommandHandler("base", db_entry), group=-120)
    app.add_handler(CommandHandler("db", db_entry), group=-120)

    # Если у тебя где-то осталась кнопка "📚 База игр" — пусть тоже открывает библиотеку
    app.add_handler(MessageHandler(filters.TEXT & filters.Regex(r"^📚\s*База игр"), db_entry), group=-120)

    # Inline callbacks
    app.add_handler(CallbackQueryHandler(db_callbacks, pattern=r"^db\|"), group=-120)
