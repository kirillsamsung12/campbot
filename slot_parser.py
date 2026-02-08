"""
Парсинг ситуации пользователя → слоты.
"""
import re
from typing import Optional
from config import RE_AGE_RANGE, RE_AGE_SINGLE, RE_TIME_MINUTES, RE_NO_CONTACT, RE_HIGH_CONTACT


def parse_age_group(text: str) -> Optional[str]:
    """Определяет возрастную группу из текста."""
    t = (text or "").lower()
    
    # Явные слова
    if "младш" in t:
        return "junior"
    if "средн" in t:
        return "middle"
    if "старш" in t or "подрост" in t:
        return "senior"
    
    # Диапазон возрастов
    m = RE_AGE_RANGE.search(t)
    if m:
        # Проверяем, что это не "7-10 дней смены"
        start, end = m.start(), m.end()
        context = t[max(0, start-15):end+10]
        if "смен" in context or "дн" in context[end-start:]:
            pass  # Это про смену, не про возраст
        else:
            a, b = int(m.group(1)), int(m.group(2))
            lo, hi = min(a, b), max(a, b)
            if hi <= 8:
                return "junior"
            if lo >= 14:
                return "senior"
            return "middle"
    
    # Одиночный возраст
    m = RE_AGE_SINGLE.search(t)
    if m:
        age = int(m.group(1))
        if age <= 8:
            return "junior"
        if age >= 14:
            return "senior"
        return "middle"
    
    # По контексту "* отряд" — часто пишут "младший/средний/старший отряд"
    if re.search(r"младш\w*\s+отряд", t):
        return "junior"
    if re.search(r"средн\w*\s+отряд", t):
        return "middle"
    if re.search(r"старш\w*\s+отряд", t):
        return "senior"
    
    return None


def parse_place(text: str) -> Optional[str]:
    """Определяет место проведения."""
    t = (text or "").lower()
    
    if "автобус" in t:
        return "bus"
    if any(x in t for x in ["на улиц", "улица", "площадк", "поляна"]):
        return "outdoor"
    if any(x in t for x in ["актов", "в зале", "зал "]):
        return "hall"
    if any(x in t for x in ["комнат", "в отрядк", "отрядка", "в корпус"]):
        return "room"
    
    return None


def parse_props(text: str) -> Optional[str]:
    """Определяет наличие реквизита."""
    t = (text or "").lower()
    
    if any(x in t for x in ["без реквизит", "без инвентар", "ничего нет"]):
        return "no"
    if any(x in t for x in ["есть мяч", "есть стул", "есть верёв", "с реквизит"]):
        return "yes"
    
    return None


def parse_quiet(text: str) -> Optional[bool]:
    """Определяет, нужно ли тихо."""
    t = (text or "").lower()
    
    if any(x in t for x in ["тихо", "тихую", "отбой", "перед сном", "спят", "не шуметь"]):
        return True
    if any(x in t for x in ["можно шуметь", "громко", "шумн"]):
        return False
    
    return None


def parse_contact(text: str) -> Optional[str]:
    """Определяет уровень контакта."""
    t = (text or "").lower()
    
    if RE_NO_CONTACT.search(t):
        return "minimal"
    if RE_HIGH_CONTACT.search(t):
        return "high"
    
    return None


def parse_time_minutes(text: str) -> Optional[int]:
    """Определяет доступное время в минутах."""
    t = (text or "").lower()
    
    m = RE_TIME_MINUTES.search(t)
    if m:
        return int(m.group(1))
    
    if any(x in t for x in ["до ужина", "перед ужином"]):
        return 30
    if any(x in t for x in ["5 минут", "пять минут", "быстр"]):
        return 5
    
    return None


def parse_energy_need(text: str) -> Optional[str]:
    """Определяет нужный уровень энергии."""
    t = (text or "").lower()
    
    if any(x in t for x in ["успокоить", "расслабить", "отдохнуть", "спокойн"]):
        return "low"
    if any(x in t for x in ["разогреть", "раскачать", "взбодрить", "энергии много"]):
        return "high"
    
    return None


def normalize_slots(situation: str, initial_slots: Optional[dict] = None) -> dict:
    """
    Парсит ситуацию и возвращает слоты.
    Не перезаписывает уже заполненные слоты из initial_slots.
    """
    slots = dict(initial_slots or {})
    
    # Возраст
    if slots.get("age_group") is None:
        slots["age_group"] = parse_age_group(situation)
    
    # Место
    if slots.get("place") is None:
        slots["place"] = parse_place(situation)
    
    # Реквизит
    if slots.get("props") is None:
        slots["props"] = parse_props(situation)
    
    # Тихо
    if slots.get("quiet") is None:
        slots["quiet"] = parse_quiet(situation)
    
    # Контакт
    if slots.get("contact") is None:
        slots["contact"] = parse_contact(situation)
    
    # Время
    if slots.get("time_minutes") is None:
        slots["time_minutes"] = parse_time_minutes(situation)
    
    # Энергия
    if slots.get("energy_need") is None:
        slots["energy_need"] = parse_energy_need(situation)
    
    return slots