"""
Загрузка и индексация игр + хуков.
"""

import json
import re
import random
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent
GAMES_PATH = BASE_DIR / "data" / "games.json"
HOOKS_PATH = BASE_DIR / "data" / "hooks.json"


def _normalize_name(name: str) -> str:
    """Нормализует название для сравнения."""
    if not name:
        return ""
    return " ".join(name.lower().split())


class DataStore:
    """Синглтон для хранения игр и хуков."""

    _instance: Optional["DataStore"] = None

    def __new__(cls) -> "DataStore":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._loaded = False
        return cls._instance

    def __init__(self):
        if self._loaded:
            return
        self._games: list[dict] = []
        self._hooks: list[dict] = []
        self._hooks_by_name: dict[str, dict] = {}
        self._load()
        self._loaded = True

    def _load(self):
        # Загрузка игр
        if GAMES_PATH.exists():
            try:
                data = json.loads(GAMES_PATH.read_text(encoding="utf-8"))
                self._games = data if isinstance(data, list) else data.get("games", [])
                print(f"[DataStore] Loaded {len(self._games)} games")
            except Exception as e:
                print(f"[DataStore] Failed to load games: {e}")
                self._games = []
        else:
            print(f"[DataStore] Games file not found: {GAMES_PATH}")

        # Загрузка хуков
        if HOOKS_PATH.exists():
            try:
                data = json.loads(HOOKS_PATH.read_text(encoding="utf-8"))
                self._hooks = data if isinstance(data, list) else []
                print(f"[DataStore] Loaded {len(self._hooks)} hooks")
            except Exception as e:
                print(f"[DataStore] Failed to load hooks: {e}")
                self._hooks = []
        else:
            print(f"[DataStore] Hooks file not found: {HOOKS_PATH}")

        # Индексация хуков
        for hook in self._hooks:
            if not isinstance(hook, dict):
                continue
            game_name = hook.get("game_name", "")
            if game_name:
                normalized = _normalize_name(game_name)
                self._hooks_by_name[normalized] = hook

        print(f"[DataStore] Indexed {len(self._hooks_by_name)} hooks by name")

    @property
    def games(self) -> list[dict]:
        return self._games

    @property
    def hooks(self) -> list[dict]:
        return self._hooks

    def get_hook_for_game(self, game: dict) -> Optional[dict]:
        """Находит хук для игры."""
        title = game.get("title") or game.get("name") or ""
        normalized = _normalize_name(title)

        hook_data = self._hooks_by_name.get(normalized)

        if not hook_data:
            for hook_name, hook in self._hooks_by_name.items():
                if hook_name in normalized or normalized in hook_name:
                    hook_data = hook
                    break

        if not hook_data:
            return None

        zagony = hook_data.get("zagony", [])
        zagon = random.choice(zagony) if zagony else None

        bright_points = hook_data.get("bright_points", [])
        bright_point = random.choice(bright_points) if bright_points else None

        return {
            "zagon": zagon,
            "bright_point": bright_point,
            "game_name": hook_data.get("game_name"),
        }

    def get_game_by_id(self, game_id: int) -> Optional[dict]:
        for g in self._games:
            if g.get("id") == game_id:
                return g
        return None


def get_store() -> DataStore:
    return DataStore()


# ═══════════════════════════════════════════════════════════
# Функции-обёртки
# ═══════════════════════════════════════════════════════════

def get_all_games() -> list[dict]:
    return get_store().games


def get_all_hooks() -> list[dict]:
    return get_store().hooks


def get_hook_for_game(game: dict) -> Optional[dict]:
    return get_store().get_hook_for_game(game)


def get_game_by_id(game_id: int) -> Optional[dict]:
    return get_store().get_game_by_id(game_id)


# ═══════════════════════════════════════════════════════════
# Определение блока игры (ЕДИНСТВЕННАЯ версия!)
# ═══════════════════════════════════════════════════════════

def _norm_block(s: str) -> str:
    """Нормализует название блока."""
    s = (s or "").lower().replace("ё", "е")
    s = s.replace(""", '"').replace(""", '"').replace("«", '"').replace("»", '"')
    s = re.sub(r"[\.\,\:\;\(\)\[\]\{\}]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def get_block_code(game: dict) -> str:
    """
    Возвращает короткий block_code для игры.

    Поддерживает:
    - game["block_code"] / game["block"] (если уже есть)
    - game["original_block"] на русском (маппинг по ключевым словам)
    """
    if not game:
        return ""

    # 1) если в данных уже есть нормальный код
    for k in ("block_code", "block"):
        v = (game.get(k) or "").strip()
        if v:
            v2 = v.lower().strip()
            # если это уже наш короткий код — отдаём
            if v2 in {
                "tactile","intro","intro_fix","intro_deep",
                "team","leader","calm","relief",
                "mixer","mixer_focus","prank",
                "hall","bus","drafts","other",
            }:
                return v2

    # 2) маппинг из original_block (русские названия)
    ob = (game.get("original_block") or "").lower().replace("ё", "е").strip()
    if not ob:
        return ""

    # приоритет важен (например "знакомство" может встречаться в разных формулировках)
    patterns = [
        ("calm",        [r"эмоцион", r"напряж", r"разряд", r"успоко"]),
        ("team",        [r"команд", r"сплоч", r"командообраз", r"конфликт"]),
        ("tactile",     [r"тактил", r"телесн", r"обним", r"контакт"]),
        ("intro_deep",  [r"углуб", r"глубок"]),
        ("intro_fix",   [r"закреп"]),
        ("intro",       [r"первич", r"знаком"]),
        ("leader",      [r"лидер", r"рол"]),
        # "тихие/отрядка" — в проекте это обычно не отдельный блок, а quiet=True + mixer_focus
        ("mixer_focus", [r"внимател", r"вниман", r"фокус", r"тих", r"отрядк"]),
        ("prank",       [r"розыгрыш", r"пранк", r"прикол", r"подкол"]),
        ("mixer",       [r"миксер", r"перемеш"]),
        ("hall",        [r"зал", r"с залом", r"актов"]),
        ("bus",         [r"автобус", r"в дороге", r"по пути"]),
        ("drafts",      [r"сквозняк", r"длительн", r"механик"]),
    ]

    for code, pats in patterns:
        for pat in pats:
            if re.search(pat, ob):
                return code

    return "other"

