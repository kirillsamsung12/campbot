#!/usr/bin/env python3
from data_store import get_store

store = get_store()

print(f"\n=== РЕЗУЛЬТАТ ===")
print(f"Игр загружено: {len(store.games)}")
print(f"Хуков загружено: {len(store.hooks)}")

if not store.games:
    print("\nОШИБКА: Игры не загружены!")
    print("Проверь файл data/games.json")
    exit(1)

if not store.hooks:
    print("\nОШИБКА: Хуки не загружены!")
    print("Проверь файл data/hooks.json")
    exit(1)

print(f"\n=== ПРОВЕРКА СВЯЗИ ===")
found = 0
not_found = 0

for game in store.games[:10]:
    title = game.get("title") or game.get("name", "???")
    hook = store.get_hook_for_game(game)
    if hook and (hook.get("zagon") or hook.get("bright_point")):
        found += 1
        z = (hook.get("zagon") or "")[:40]
        print(f"OK: {title[:30]}")
        print(f"    Загон: {z}...")
    else:
        not_found += 1
        print(f"НЕТ ХУКА: {title[:30]}")

print(f"\n=== ИТОГО ===")
print(f"Найдено хуков: {found}")
print(f"Не найдено: {not_found}")
