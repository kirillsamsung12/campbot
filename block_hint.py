"""
Определение целевого блока игр по тексту ситуации.

ВАЖНОЕ из требований:
- "эмоционалка/снять эмоциональное напряжение" => calm (жёсткий приоритет)
- конфликт/драка/два лагеря => team
- ожидание перед столовой/мероприятием => миксеры, легко оборвать; НЕ prank, НЕ attention(mixer_focus)
- дождь/отрядка/тихо => quiet=True и предпочесть тихие/внимательность (mixer_focus)
- первые 3 дня: часто tactile в начале, если не было тактилки
- если в тексте указан день >=4: не спрашивать org_period_done (ставим yes)
"""

import re
from typing import Optional

# Regex-паттерны для fallback определения блока
BLOCK_PATTERNS = {
    "calm": [
        r"снять\s*.*напряж",
        r"снятие\s*.*напряж",
        r"эмоциональн\w*\s*напряж",
        r"эмоционал[ьк]",
        r"успокоить",
        r"расслабить",
        r"разрядк",
        r"выплеснуть\s*эмоци",
    ],
    "intro": [
        r"знаком",
        r"не знают им[её]н",
        r"новый отряд",
        r"запомнить имена",
    ],
    "team": [
        r"сплоти",
        r"сплоч",
        r"конфликт",
        r"объединить",
        r"командообраз",
        r"два лагеря",
        r"вражд",
        r"драк",
    ],
    "tactile": [
        r"тактил",
        r"обнимашк",
        r"прикоснов",
        r"телесн\w*\s*контакт",
    ],
    "mixer": [
        r"миксер",
        r"перемешать",
        r"быстро познаком",
    ],
    "mixer_focus": [
        r"внимательност",
        r"тихо",
        r"тишин",
        r"наблюдател",
        r"сосредоточ",
    ],
    "prank": [
        r"розыгрыш",
        r"подкол",
        r"прикол",
        r"развести",
    ],
    "hall": [r"\bзал\b", r"с залом", r"на сцене", r"актовый"],
    "bus": [r"автобус", r"в дороге", r"по пути"],
    "drafts": [r"сквозняк", r"ветер", r"продуло"],
}

BLOCK_LABELS = {
    "tactile": "🫂 Тактильный контакт",
    "intro": "🤝 Первичное знакомство",
    "intro_fix": "🤝 Закрепление знакомства",
    "intro_deep": "🤝 Углублённое знакомство",
    "team": "🤜🤛 Командообразование",
    "leader": "👑 Выявление лидера",
    "calm": "😌 Снятие эмоционального напряжения",
    "relief": "😌 Снятие эмоционального напряжения",
    "mixer": "🎲 Миксеры",
    "mixer_focus": "👀 Миксеры на внимательность",
    "prank": "🎭 Миксеры-розыгрыши",
    "hall": "🎤 Игры с залом",
    "bus": "🚌 Игры в автобусе",
    "drafts": "🌬️ Сквозняки",
    "other": "🎮 Разное",
}

def get_block_label(code: str) -> str:
    return BLOCK_LABELS.get(code, code or "other")

def _match_any_regex(t: str, patterns: list[str]) -> bool:
    for p in patterns:
        if re.search(p, t, re.IGNORECASE):
            return True
    return False

def _extract_day(t: str) -> Optional[int]:
    m = re.search(r"\b(\d{1,2})\s*[-]?\s*(?:й|ый|ой)?\s*д(?:ень|ня)\b", t)
    if not m:
        return None
    try:
        return int(m.group(1))
    except Exception:
        return None

def detect_block_hint(situation: str, slots: Optional[dict] = None) -> Optional[str]:
    t = (situation or "").lower().replace("ё", "е")
    if slots is None:
        slots = {}

    def has(*w: str) -> bool:
        return any(x in t for x in w)

    # --- slots init ---
    excludes = set(slots.get("exclude_blocks", []) or [])
    related = set(slots.get("related_hints", []) or [])

    # --- day/org logic ---
    day = _extract_day(t)
    if day is not None and day >= 4 and slots.get("org_period_done") is None:
        # чтобы бот не спрашивал org_period_done
        slots["org_period_done"] = "yes"

    org_done = slots.get("org_period_done")
    is_org = (org_done == "no") or (day is not None and day <= 3) or has("день заезда", "первый день")

    # --- context flags ---
    waiting = has(
        "ждем", "ждете", "ждёте", "ожида", "очеред", "в столовую", "у столовой",
        "перед столовой", "перед мероприятием", "ждут"
    )
    rainy_quiet = has("дожд", "отрядк", "в отрядке", "тихо", "в помещении", "в комнате")
    conflict = has("подрал", "драка", "побил", "конфликт", "конфликтуют", "разделил", "два лагеря", "враждуют", "вражда")

    tactile_done_text = has("потактили", "тактилку уже", "тактилку провел", "тактилку провела")
    tactile_done_slot = (slots.get("tactile_done") == "yes")
    tactile_done = tactile_done_text or tactile_done_slot

    if tactile_done:
        excludes.add("tactile")

    # ожидание: НЕ prank, НЕ attention(mixer_focus)
    if waiting:
        excludes.update({"prank", "mixer_focus"})

    # дождь/отрядка/тихо => quiet
    if rainy_quiet and slots.get("quiet") is None:
        slots["quiet"] = True

    # --- PRIORITY 1: CALM ---
    calm_triggers = [
        "эмоционал", "эмоционалка",
        "эмоциональное напряжение",
        "снять напряжение", "снятие напряжения",
        "снять эмоциональное", "снятие эмоционального",
        "разрядка", "разрядить",
        "выплеснуть эмоции", "успокоить детей", "успокоить отряд"
    ]
    if any(x in t for x in calm_triggers) or _match_any_regex(t, BLOCK_PATTERNS.get("calm", [])):
        # если calm — не предлагаем prank/mixer_focus как “случайно подходящее”
        excludes.update({"prank"})
        related.update({"trust"})  # если у тебя есть такой блок в данных
        slots["exclude_blocks"] = sorted(excludes)
        slots["related_hints"] = sorted(related)
        return "calm"

    # --- PRIORITY 2: конфликт => team ---
    if conflict or _match_any_regex(t, BLOCK_PATTERNS.get("team", [])):
        slots["exclude_blocks"] = sorted(excludes)
        slots["related_hints"] = sorted(related)
        return "team"

    # --- place-driven (если явно сказано) ---
    if _match_any_regex(t, BLOCK_PATTERNS.get("bus", [])):
        slots["exclude_blocks"] = sorted(excludes)
        slots["related_hints"] = sorted(related)
        return "bus"
    if _match_any_regex(t, BLOCK_PATTERNS.get("hall", [])):
        slots["exclude_blocks"] = sorted(excludes)
        slots["related_hints"] = sorted(related)
        return "hall"
    if _match_any_regex(t, BLOCK_PATTERNS.get("drafts", [])):
        slots["exclude_blocks"] = sorted(excludes)
        slots["related_hints"] = sorted(related)
        return "drafts"

    # --- оргпериод: тактилка в первые дни, если не было ---
    if is_org and not tactile_done:
        beginish = has("в начале", "с утра", "перед знакомством", "на старте", "начать")
        if beginish or (day is not None and day <= 3 and not has("после", "в конце")):
            slots["exclude_blocks"] = sorted(excludes)
            slots["related_hints"] = sorted(related)
            return "tactile"

    # --- знакомство ---
    if _match_any_regex(t, BLOCK_PATTERNS.get("intro", [])) or has("знаком", "имена", "новый отряд"):
        # грубая градация по дням
        if day == 1 or has("первый день", "день заезда"):
            block = "intro"
        elif day in (2, 3):
            block = "intro_fix"
        else:
            block = "intro_deep"
        slots["exclude_blocks"] = sorted(excludes)
        slots["related_hints"] = sorted(related)
        return block

    # --- ожидание (если ничего сильнее нет) => mixer ---
    if waiting:
        slots["exclude_blocks"] = sorted(excludes)
        slots["related_hints"] = sorted(related)
        return "mixer"

    # --- дождь/тихо (если ничего сильнее нет) => attention/quiet ---
    if rainy_quiet:
        slots["exclude_blocks"] = sorted(excludes)
        slots["related_hints"] = sorted(related)
        return "mixer_focus"

    # --- fallback по regex приоритетом ---
    priority = ["team", "intro", "tactile", "mixer_focus", "mixer", "prank", "hall", "bus", "drafts"]
    for b in priority:
        if _match_any_regex(t, BLOCK_PATTERNS.get(b, [])):
            slots["exclude_blocks"] = sorted(excludes)
            slots["related_hints"] = sorted(related)
            return b

    slots["exclude_blocks"] = sorted(excludes)
    slots["related_hints"] = sorted(related)
    return None
