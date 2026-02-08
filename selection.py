"""
Фильтрация и ранжирование игр.
БЛОК — главный приоритет!
Поддерживает related_hints (альтернативные блоки из block_hint.py через slots).
"""

from typing import Optional

import random

from data_store import get_all_games, get_block_code
from config import SCORE_WEIGHTS, PLACE_MAP

# Эти штуки могут отсутствовать в твоём config.py — тогда просто отключатся
try:
    from config import RELATED_BLOCKS  # dict[str, list[str]]
except Exception:
    RELATED_BLOCKS = {}

try:
    from config import ANTI_TAGS  # dict[str, list[str]]
except Exception:
    ANTI_TAGS = {}


def _w(key: str, default: int = 0) -> int:
    """Безопасно взять вес из SCORE_WEIGHTS."""
    try:
        return int(SCORE_WEIGHTS.get(key, default))
    except Exception:
        return default


def _age_matches(game: dict, age_group: str) -> tuple[bool, int]:
    """
    Приоритеты по возрасту (если пользователь указал age_group):
    1) exact-only: игра подходит ТОЛЬКО этому возрасту (например ["senior"])
    2) any: игра подходит любому возрасту (пусто или содержит "any")
    3) overlap: игра подходит нескольким возрастам, включая нужный (например ["middle","senior"])
    4) mismatch: не содержит нужный возраст (сильный штраф, но не бан)

    Это даёт "веса рандома": топ будет чаще из (1), потом (2), потом (3).
    """
    if not age_group:
        return True, 0

    logistics = game.get("logistics") or {}
    age_suit = logistics.get("age_suitability") or []

    tags = set()
    for x in age_suit:
        if not x:
            continue
        tags.add(str(x).strip().lower())

    # пусто = any
    if not tags:
        tags = {"any"}

    # веса (если нет в config, будут дефолты)
    w_exact_only = _w("age_exact_only", _w("age_exact", 40))
    w_any = _w("age_any", _w("age_compatible", 22))
    w_overlap = _w("age_overlap", 14)
    w_mismatch = -abs(_w("age_mismatch_penalty", 45))  # сильный штраф

    # 2) any
    if "any" in tags:
        return True, w_any

    # 1) exact-only / 3) overlap
    if age_group in tags:
        if len(tags) == 1:
            return True, w_exact_only
        return True, w_overlap

    # 4) mismatch
    return True, w_mismatch

def _place_matches(game: dict, place: Optional[str]) -> tuple[bool, int]:
    """Проверяет соответствие места."""
    if not place:
        return True, 0

    env = game.get("environment") or {}
    loc_tags = env.get("location_tags") or []

    if not loc_tags or "any" in loc_tags:
        return True, _w("place_compatible")

    wanted_tags = PLACE_MAP.get(place, [place])
    for tag in wanted_tags:
        if tag in loc_tags:
            return True, _w("place_exact")

    return False, 0


def _props_matches(game: dict, props: Optional[str]) -> tuple[bool, int]:
    """Проверяет соответствие реквизита."""
    if props is None:
        return True, 0

    logistics = game.get("logistics") or {}
    props_info = logistics.get("props") or {}
    required = props_info.get("required", False)

    if props == "no":
        if required:
            return False, 0
        return True, _w("props_no_required")

    return True, 0


def _quiet_matches(game: dict, quiet: Optional[bool]) -> tuple[bool, int]:
    """Проверяет соответствие шуму."""
    if quiet is None:
        return True, 0

    env = game.get("environment") or {}
    noise = env.get("noise_level", "normal")

    gt = game.get("gameplay_tags") or {}
    energy = gt.get("energy_level", "Medium")

    if quiet:
        if noise == "loud":
            return False, 0
        if energy == "High":
            return False, 0
        if noise == "silent":
            return True, _w("noise_match")
        return True, 0

    return True, 0


def _contact_matches(game: dict, contact: Optional[str]) -> tuple[bool, int]:
    """Проверяет соответствие контакта."""
    if contact is None:
        return True, 0

    gt = game.get("gameplay_tags") or {}
    interaction = gt.get("interaction_type") or []
    has_physical = "Physical" in interaction

    if contact == "minimal":
        if has_physical:
            return False, 0
    elif contact == "high":
        if has_physical:
            return True, _w("contact_match")

    return True, 0


def _duration_matches(game: dict, time_minutes: Optional[int]) -> tuple[bool, int]:
    """Проверяет соответствие времени."""
    if time_minutes is None:
        return True, 0

    logistics = game.get("logistics") or {}
    dur = logistics.get("duration_minutes") or {}
    avg = dur.get("avg")

    if avg is None:
        return True, 0

    if avg <= time_minutes:
        return True, _w("duration_fit")

    if avg > time_minutes + 10:
        return False, 0

    return True, _w("duration_too_long")


def _check_anti_tags(game: dict, block_hint: Optional[str]) -> bool:
    """
    Проверяет антитеги — игры которые НЕ подходят для блока.
    Возвращает True если игра ЗАБЛОКИРОВАНА.
    """
    if not block_hint or block_hint not in ANTI_TAGS:
        return False

    anti = ANTI_TAGS[block_hint]

    gt = game.get("gameplay_tags") or {}
    env = game.get("environment") or {}

    # energy_level
    if gt.get("energy_level") in anti:
        return True

    # interaction_type (список)
    for itype in (gt.get("interaction_type") or []):
        if itype in anti:
            return True

    # noise_level
    if env.get("noise_level") in anti:
        return True

    return False


def _block_score(game: dict, block_hint: Optional[str], related_hints: Optional[list[str]] = None) -> int:
    """ГЛАВНЫЙ бонус за совпадение блока + бонус за альтернативные блоки из related_hints."""
    if not block_hint:
        return 0

    game_block = get_block_code(game)
    if not game_block:
        return 0

    # 1) точное совпадение
    if game_block == block_hint:
        return _w("block_exact")

    # 2) альтернативы из slots["related_hints"]
    if related_hints and game_block in set(related_hints):
        return _w("block_related")

    # 3) RELATED_BLOCKS из конфига
    related = RELATED_BLOCKS.get(block_hint, [])
    if game_block in related:
        return _w("block_related")

    # 4) fallback-группы (если RELATED_BLOCKS пустой)
    if not RELATED_BLOCKS:
        related_groups = [
            {"intro_primary", "intro_fix", "intro_deep", "tactile", "intro"},
            {"mixer", "mixer_focus", "prank"},
            {"calm", "team", "trust", "leader"},
        ]
        for group in related_groups:
            if block_hint in group and game_block in group:
                return _w("block_related")

    return 0


def _keyword_score(game: dict, situation: str) -> int:
    """Бонус за совпадение ключевых слов."""
    keywords = game.get("search_keywords") or []
    if not keywords:
        return 0

    text = (situation or "").lower()
    score = 0

    for kw in keywords:
        if (kw or "").lower() in text:
            score += _w("keyword_match")

    return min(score, 25)  # чтобы ключевые слова не перебивали блок


def score_game(game: dict, situation: str, slots: dict, block_hint: Optional[str]) -> int:
    """Вычисляет итоговый score игры."""

    # === исключённые блоки (например "тактилка уже была" или "ожидание: без prank") ===
    excludes = set((slots or {}).get("exclude_blocks", []))
    game_block = get_block_code(game)
    if game_block and game_block in excludes:
        return -1000

    # STRICT RULE: если ситуация = calm, нельзя отдавать mixer/прочее
    if block_hint == "calm" and game_block and game_block not in ("calm", "relief"):
        return -1000


    # жёсткий фильтр по антитегам
    if _check_anti_tags(game, block_hint):
        return -1000

    total = 0

    # БЛОК — главный приоритет
    block_bonus = _block_score(game, block_hint, (slots or {}).get("related_hints"))
    total += block_bonus
    if block_hint and block_bonus == 0:
        total -= 30  # штраф за “не тот блок”

    # Возраст
    ok, bonus = _age_matches(game, slots.get("age_group"))
    if not ok:
        return -1000
    total += bonus

    # Место (мягко)
    ok, bonus = _place_matches(game, slots.get("place"))
    if not ok:
        total -= 20
    else:
        total += bonus

    # Реквизит
    ok, bonus = _props_matches(game, slots.get("props"))
    if not ok:
        return -1000
    total += bonus

    # Шум
    ok, bonus = _quiet_matches(game, slots.get("quiet"))
    if not ok:
        return -1000
    total += bonus

    # Контакт
    ok, bonus = _contact_matches(game, slots.get("contact"))
    if not ok:
        return -1000
    total += bonus

    # Время
    ok, bonus = _duration_matches(game, slots.get("time_minutes"))
    if not ok:
        return -1000
    total += bonus

    # Ключевые слова
    total += _keyword_score(game, situation)

    return total


def select_games(
    situation: str,
    slots: dict,
    block_hint: Optional[str] = None,
    top_k: int = 12
) -> list[dict]:
    """
    Выбирает топ-k игр.

    ПРИОРИТЕТ:
    1) block_hint (+ related_hints)
    2) возраст
    3) место/ограничения
    4) ключевые слова
    """
    games = get_all_games()
    scored: list[dict] = []

    for g in games:
        s = score_game(g, situation, slots, block_hint)
        if s > -500:
            gg = dict(g)
            gg["_score"] = s
            gg["_block_hint"] = block_hint
            scored.append(gg)

    scored.sort(key=lambda x: x["_score"], reverse=True)
    # --- RANDOM_TOP_POOL: рандомим среди почти равных лучших ---
    if scored:
        top = scored[0]["_score"]
        # окно "почти равных": для миксеров шире
        delta = 12 if (block_hint in ("mixer", "mixer_focus", "prank", "filler", "mixer_attention")) else 6
        k = 0
        while k < len(scored) and scored[k]["_score"] >= top - delta:
            k += 1
        k = max(1, min(k, 12))  # не больше 12 в пуле
        if k > 1:
            first = random.choice(scored[:k])
            scored.remove(first)
            scored.insert(0, first)
    # --- shuffle near-ties (почти одинаковые по score) ---
    if scored:
        top = scored[0]["_score"]
        # для миксеров/ожидания/разнообразия делаем шире окно
        delta = 8 if (block_hint in ("mixer", "mixer_focus", "prank", "filler")) else 0
        if delta > 0:
            k = 0
            while k < len(scored) and scored[k]["_score"] >= top - delta:
                k += 1
            head = scored[:k]
            random.shuffle(head)
            scored[:k] = head
    # --- shuffle ties (если одинаковый score) ---
    i = 0
    while i < len(scored):
        j = i + 1
        while j < len(scored) and scored[j]["_score"] == scored[i]["_score"]:
            j += 1
        if j - i > 1:
            random.shuffle(scored[i:j])
        i = j
    return scored[:top_k]
