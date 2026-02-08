"""
Выбор локального хука для игры на основе ситуации.
"""
import random
from typing import Optional
from data_store import get_hooks_for_game


def _sel_matches(hook: dict, slots: dict) -> int:
    """
    Подсчёт совпадений между sel полями хука и слотами.
    Возвращает score (чем больше — тем лучше).
    """
    sel = hook.get("sel") or {}
    score = 0
    
    # Возраст
    age_group = slots.get("age_group")
    if age_group:
        age_min = sel.get("age_min", 0)
        age_max = sel.get("age_max", 99)
        
        age_ranges = {
            "junior": (6, 8),
            "middle": (9, 13),
            "senior": (14, 17),
        }
        
        if age_group in age_ranges:
            lo, hi = age_ranges[age_group]
            if age_min <= hi and age_max >= lo:
                score += 5
    
    # Место
    place = slots.get("place")
    hook_place = sel.get("place")
    if place and hook_place:
        place_map = {
            "room": ["hall", "room", "any"],
            "hall": ["hall", "any"],
            "outdoor": ["outdoor", "any"],
            "bus": ["bus", "any"],
        }
        if hook_place in place_map.get(place, [place]):
            score += 3
    
    # Шум
    if slots.get("quiet") and sel.get("noise") in ("low", "mid"):
        score += 2
    
    # Контакт
    contact = slots.get("contact")
    hook_contact = sel.get("contact")
    if contact and hook_contact:
        if contact == "high" and hook_contact == "high":
            score += 2
        elif contact == "minimal" and hook_contact in ("none", "low"):
            score += 2
    
    return score


def select_hook(game_id: int, slots: dict, user_cache: Optional[dict] = None) -> Optional[dict]:
    """
    Выбирает лучший хук для игры на основе ситуации.
    
    Args:
        game_id: ID игры
        slots: Текущие слоты
        user_cache: Кэш уже показанных хуков (game_id → hook)
    
    Returns:
        Выбранный хук или None
    """
    # Проверяем кэш
    if user_cache and game_id in user_cache:
        return user_cache[game_id]
    
    hooks = get_hooks_for_game(game_id)
    if not hooks:
        return None
    
    # Считаем score для каждого хука
    scored = []
    for h in hooks:
        s = _sel_matches(h, slots)
        
        # Бонус за universal_candidate
        if h.get("universal_candidate"):
            s += 10
        
        scored.append((h, s))
    
    # Сортируем по убыванию score
    scored.sort(key=lambda x: x[1], reverse=True)
    
    # Берём лучшие (с одинаковым максимальным score)
    if not scored:
        return None
    
    max_score = scored[0][1]
    best = [h for h, s in scored if s == max_score]
    
    # Случайный выбор среди лучших
    chosen = random.choice(best)
    
    # Сохраняем в кэш
    if user_cache is not None:
        user_cache[game_id] = chosen
    
    return chosen


def extract_hook_texts(hook: Optional[dict]) -> tuple[str, str]:
    """
    Извлекает загон и яркую точку из хука.
    
    Returns:
        (zagon, bright_point)
    """
    if not hook:
        return "", ""
    
    return (
        (hook.get("zagon") or "").strip(),
        (hook.get("bright_point") or "").strip()
    )