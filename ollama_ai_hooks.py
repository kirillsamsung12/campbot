# -*- coding: utf-8 -*-
"""
Генерация уникальных загонов и ярких точек через Ollama AI.
(только пробелы, без табов)
"""
import json
import re
import difflib
import asyncio
import time
import logging
from typing import Optional

import re

_BAD_ZAGON = re.compile(
    r"(ваша задача|твоя задача|нужно|надо|должн|правил|запрещ|нельзя|не шум|не бег|не трог|не кас|"
    r"в течение|сейчас мы|ваша миссия|ваша цель|соблюдайте|важно:)",
    re.IGNORECASE
)

def sanitize_zagon(z: str, max_sentences: int = 2, max_chars: int = 260) -> str:
    """
    Делает загон именно "подводкой": 1-2 предложения атмосферы, без правил/инструкций.
    """
    z = (z or "").strip()
    if not z:
        return z

    parts = re.split(r"(?<=[.!?])\s+", z)
    keep = []
    for p in parts:
        p2 = p.strip()
        if not p2:
            continue
        if _BAD_ZAGON.search(p2):
            continue
        keep.append(p2)
        if len(keep) >= max_sentences:
            break

    out = " ".join(keep).strip()
    if not out:
        out = (parts[0].strip() if parts else z)

    return out[:max_chars].rstrip()


def sanitize_bright_point(bp: str, one_flashlight: bool = True) -> str:
    """
    Лёгкая правка "яркой точки" под ограничения: без крика/хлопков, один фонарик у ведущего.
    """
    bp = (bp or "").strip()
    if not bp:
        return bp

    # убираем шумовые триггеры
    bp = re.sub(r"\bкрикн(ет|ите|ул|ули)\b", "тихо скажет", bp, flags=re.IGNORECASE)
    bp = re.sub(r"\bхлоп(ок|ните|нуть|ает)\b", "жест", bp, flags=re.IGNORECASE)
    bp = re.sub(r"\bаплодисмент(ы|ировать|ируем)\b", "жест пальцами", bp, flags=re.IGNORECASE)

    if one_flashlight:
        # если модель пишет "все поднимают фонарик" — приводим к одному фонарику
        bp = re.sub(r"все\s+одновременно\s+поднимают\s+фонарик", "вожатый поднимает фонарик", bp, flags=re.IGNORECASE)
        bp = re.sub(r"каждый\s+поднимает\s+фонарик", "каждый поднимает ладонь", bp, flags=re.IGNORECASE)

    return bp


from ollama_model_router import OllamaModelRouter
from config import OLLAMA_MODELS

log = logging.getLogger("ollama.ai_hooks")
_router = OllamaModelRouter()

ALLOWED_BRIGHT_TYPES = {
    "freeze_frame", "secret_password", "magic_gesture",
    "team_symbol", "silent_cheer", "slow_motion", "count_switch",
}

RE_FORBIDDEN = re.compile(r"\b(игра|поиграем|правила|кто хочет|если хотите|по желанию)\b", re.IGNORECASE)
RE_SLEEPY = re.compile(r"\b(вдох|выдох|закры(л|ть)\s+глаза|уснул|засыпа)\b", re.IGNORECASE)
RE_SHOUT = re.compile(r"\b(кричим|крик|во\s+весь\s+голос|ор[её]м|визг)\b", re.IGNORECASE)


def _build_messages(game: dict, situation: str, slots: dict, avoid_zagon: str = "", avoid_bright: str = "") -> list[dict]:
    system = (
        "Ты методист лагерных игр. Тебе дана ОДНА игра.\n"
        "Сгенерируй ТОЛЬКО JSON-объект:\n"
        '{"zagon":"...", "bright_type":"...", "bright_point":"..."}\n\n'
        "ОГРАНИЧЕНИЯ:\n"
        "- Загон: 2-4 предложения, мотивация/миссия, НЕ пересказ правил\n"
        "- В загоне НЕЛЬЗЯ: слова «игра», «поиграем», «правила»\n"
        "- Не называть название активности в загоне\n"
        "- Без крика и ора\n"
        "- Без «сонных» финалов: вдох-выдох, закрыли глаза\n"
        "- Яркая точка: 1-3 предложения, микро-действие + короткий сигнал\n"
        "- bright_type строго один из: freeze_frame, secret_password, magic_gesture, "
        "team_symbol, silent_cheer, slow_motion, count_switch\n\n"
        "ВАЖНО: если в запросе есть AVOID, НЕ повторяй эти формулировки. Придумай ДРУГОЙ образ/историю.\n"
        "Вывод — строго JSON, без Markdown, без комментариев."
    )

    content = game.get("content") or {}
    rules = content.get("rules_structure") or {}
    game_info = (
        f"Название: {game.get('title', '')}\n"
        f"Правила (setup): {rules.get('setup', '')}\n"
        f"Шаги: {rules.get('steps', [])}\n"
        f"Блок: {game.get('original_block', '')}"
    )

    avoid_block = ""
    if avoid_zagon or avoid_bright:
        avoid_block = (
            "\n\nAVOID (не повторять):\n"
            f"- zagon: {avoid_zagon}\n"
            f"- bright_point: {avoid_bright}"
        )

    user = (
        f"Ситуация: {situation}\n"
        f"Возраст: {slots.get('age_group', 'не указан')}\n"
        f"Место: {slots.get('place', 'не указано')}\n\n"
        f"Игра:\n{game_info}{avoid_block}"
    )

    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _extract_json(text: str) -> Optional[dict]:
    t = (text or "").strip()
    start = t.find("{")
    end = t.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(t[start:end + 1])
    except Exception:
        return None


def _normalize(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"[^a-zа-яё0-9 ]", "", s)
    return s.strip()


def _is_similar(a: str, b: str, threshold: float = 0.85) -> bool:
    a2 = _normalize(a)
    b2 = _normalize(b)
    if not a2 or not b2:
        return False
    return difflib.SequenceMatcher(None, a2, b2).ratio() >= threshold


def _quality_ok(obj: dict, avoid_zagon: str = "", avoid_bright: str = "") -> bool:
    z = (obj.get("zagon") or "").strip()
    bp = (obj.get("bright_point") or "").strip()
    bt = obj.get("bright_type")

    if not z or not bp:
        return False
    if RE_FORBIDDEN.search(z):
        return False
    if RE_SLEEPY.search(bp):
        return False
    if RE_SHOUT.search(z) or RE_SHOUT.search(bp):
        return False
    if bt not in ALLOWED_BRIGHT_TYPES:
        return False
    if avoid_zagon and _is_similar(z, avoid_zagon):
        return False
    if avoid_bright and _is_similar(bp, avoid_bright):
        return False
    return True


async def generate_ai_hook(
    *,
    game: dict,
    situation: str,
    slots: dict,
    models=None,
    model_hint: str = "",
    avoid_zagon: str = "",
    avoid_bright: str = "",
    user_request: str = "",
    turn: int = 1,
    max_attempts: int = 2,
) -> Optional[dict]:
    # Чтобы Telegram-кнопка не "висела" бесконечно
    CHAT_WAITFOR_SEC = 25.0
    ROUTER_TIMEOUT_SEC = 18.0
    TOTAL_TIMEOUT_SEC = 40.0

    t0 = time.monotonic()
    if models is None:
        models = OLLAMA_MODELS

    turn_hint = (
        f"Это итерация #{turn}. Сделай формулировки заметно другими, чем раньше. "
        "Никакого копипаста или перефразирования avoid_zagon/avoid_bright."
    )

    for _ in range(max_attempts):
        if time.monotonic() - t0 > TOTAL_TIMEOUT_SEC:
            return None

        messages = _build_messages(game, situation, slots, avoid_zagon=avoid_zagon, avoid_bright=avoid_bright)

        messages.append({
            "role": "user",
            "content": (
                "ВАЖНО:\n"
                "1) Придумай ПОЛНОСТЬЮ НОВЫЙ загон и ПОЛНОСТЬЮ НОВУЮ яркую точку.\n"
                "2) НЕЛЬЗЯ копировать или перефразировать avoid_zagon/avoid_bright.\n"
                "3) Можно менять сеттинг (космос/магия/детектив/шпионы и т.д.), но механика игры должна остаться той же.\n"
            ),
        })

        if model_hint:
            messages.append({"role": "user", "content": f"Стиль/тон: {model_hint}."})

        messages.append({"role": "user", "content": turn_hint})

        if user_request:
            messages.append({"role": "user", "content": f"Пожелание пользователя (обязательно учесть): {user_request}"})

        try:
            coro = _router.chat(messages=messages, models=models, temperature=0.95, timeout=ROUTER_TIMEOUT_SEC)
            text = await asyncio.wait_for(coro, timeout=CHAT_WAITFOR_SEC)
        except asyncio.TimeoutError:
            continue
        except Exception:
            log.exception("generate_ai_hook: router.chat failed")
            continue

        if not text:
            continue

        obj = _extract_json(text)
        if not obj:
            continue
        if not _quality_ok(obj, avoid_zagon=avoid_zagon, avoid_bright=avoid_bright):
            continue

        z = (obj.get("zagon") or "").strip()
        bp = (obj.get("bright_point") or "").strip()
        if not z or not bp:
            continue

        return {"zagon": z, "bright_point": bp}

    return None
