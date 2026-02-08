from __future__ import annotations

import json
from pathlib import Path
from threading import Lock

_PATH = Path(__file__).resolve().parent / "played_games_state.json"
_LOCK = Lock()
_DATA: dict[str, list[str]] | None = None


def _load() -> dict[str, list[str]]:
    global _DATA
    if _DATA is not None:
        return _DATA
    if _PATH.exists():
        try:
            _DATA = json.loads(_PATH.read_text(encoding="utf-8"))
            if not isinstance(_DATA, dict):
                _DATA = {}
        except Exception:
            _DATA = {}
    else:
        _DATA = {}
    return _DATA


def _save(data: dict[str, list[str]]) -> None:
    _PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_played_set(user_id: int) -> set[str]:
    with _LOCK:
        data = _load()
        arr = data.get(str(user_id), [])
        if not isinstance(arr, list):
            return set()
        return set(str(x) for x in arr)


def mark_played(user_id: int, game_id: str) -> None:
    gid = str(game_id)
    with _LOCK:
        data = _load()
        arr = data.setdefault(str(user_id), [])
        if gid not in arr:
            arr.append(gid)
        _save(data)


def clear_played_set(user_id: int) -> None:
    with _LOCK:
        data = _load()
        data[str(user_id)] = []
        _save(data)
