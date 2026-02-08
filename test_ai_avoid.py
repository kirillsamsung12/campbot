#!/usr/bin/env python3
"""Тест: проверяем что передаётся в AI"""

from data_store import get_store

store = get_store()

# Берём первую игру
game = store.games[0] if store.games else None
if not game:
    print("Нет игр!")
    exit(1)

title = game.get("title", "???")
print(f"Игра: {title}")

# Получаем хук
hook = store.get_hook_for_game(game)

if hook:
    zagon = hook.get("zagon") or ""
    bright = hook.get("bright_point") or ""
    print(f"\nЛокальный загон ({len(zagon)} символов):")
    print(f"  {zagon[:100]}...")
    print(f"\nЛокальная ЯТ ({len(bright)} символов):")
    print(f"  {bright[:100]}...")
else:
    print("\nХук НЕ НАЙДЕН!")
