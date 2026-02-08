"""
Форматирование сообщений для Telegram (БЕЗ Markdown).
"""

from typing import Optional
from block_hint import get_block_label

MAX_MESSAGE_LENGTH = 4096


def format_game_message(
    game: dict,
    zagon: Optional[str] = None,
    bright_point: Optional[str] = None,
    is_ai_generated: bool = False
) -> str:
    parts: list[str] = []

    title = game.get("title") or game.get("name") or "Без названия"
    parts.append(f"🎮 {title}")

    # Блок
    original_block = game.get("original_block")
    block_hint = game.get("_block_hint")
    if original_block:
        parts.append(f"📂 {original_block}")
    elif block_hint:
        parts.append(f"📂 {get_block_label(block_hint)}")

    parts.append("━━━━━━━━━━━━━━━━━━")

    # Загон
    if zagon:
        label = "Загон (AI)" if is_ai_generated else "Загон"
        parts.append(f"💬 {label}:\n{zagon}")

    # Правила
    content = game.get("content") or {}
    rules = (content.get("rules_structure") or {})

    setup = rules.get("setup")
    if setup:
        parts.append(f"📋 Как начать:\n{setup}")

    steps = rules.get("steps") or []
    if steps:
        steps_text = "\n".join(f"{i+1}. {step}" for i, step in enumerate(steps))
        parts.append(f"▶️ Шаги:\n{steps_text}")

    win_condition = rules.get("win_condition")
    if win_condition:
        parts.append(f"🏁 Чем заканчиваем:\n{win_condition}")

    notes = content.get("notes")
    if notes:
        parts.append(f"💡 Примечания:\n{notes}")

    # Яркая точка
    if bright_point:
        label = "Яркая точка (AI)" if is_ai_generated else "Яркая точка"
        parts.append(f"🌟 {label}:\n{bright_point}")

    # Логистика компактно
    logistics = game.get("logistics") or {}
    info_parts: list[str] = []

    dur = logistics.get("duration_minutes") or {}
    if dur.get("avg"):
        info_parts.append(f"⏱ {dur['avg']} мин")

    part = logistics.get("participants") or {}
    if part.get("optimal"):
        info_parts.append(f"👥 {part['optimal']} чел")

    age = logistics.get("age_suitability") or []
    age_map = {"junior": "6-9", "middle": "10-13", "senior": "14-17"}
    if age:
        ages = [age_map.get(a, a) for a in age[:3]]
        info_parts.append(f"🎂 {', '.join(ages)}")

    if info_parts:
        parts.append("━━━━━━━━━━━━━━━━━━")
        parts.append(" • ".join(info_parts))

    message = "\n\n".join(parts)

    if len(message) > MAX_MESSAGE_LENGTH:
        message = message[:MAX_MESSAGE_LENGTH - 50] + "\n\n... (обрезано)"

    return message


def format_ai_hook_message(zagon: str, bright_point: str) -> str:
    parts: list[str] = ["✨ Сгенерировано AI:"]
    if zagon:
        parts.append(f"🎭 Загон:\n{zagon}")
    if bright_point:
        parts.append(f"🌟 Яркая точка:\n{bright_point}")
    return "\n\n".join(parts)


def format_no_games_message() -> str:
    return (
        "Не нашёл подходящих игр.\n\n"
        "Попробуй:\n"
        "• изменить возраст/место\n"
        "• описать ситуацию иначе\n"
        "• убрать ограничения"
    )


def format_question(slot: str) -> str:
    questions = {
        # главное
        "org_period_done": "Оргпериод уже прошёл? (да/нет)",

        # уточнения (только если оргпериод НЕ прошёл)
        "tactile_done": "Тактилка уже была? (да/нет)",
        "kids_acquainted": "Дети уже познакомились? (да/нет)",
        "names_known": "Имена уже хорошо знают? (да/нет)",

        # прочие (если у тебя используются)
        "age_group": "Возраст детей? (junior/middle/senior)",
        "place": "Где будем играть?",
        "props": "Есть реквизит? (да/нет)",
        "quiet": "Нужно тихо? (да/нет)",
    }
    return questions.get(slot, "Уточни, пожалуйста:")
