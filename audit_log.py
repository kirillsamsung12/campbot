# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
USERS_DIR = LOG_DIR / "users"
_lock = asyncio.Lock()

def _ts() -> float:
    return time.time()

def _ensure_dirs():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    USERS_DIR.mkdir(parents=True, exist_ok=True)

def _append_line(path: Path, line: str) -> None:
    _ensure_dirs()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(line)

async def audit_event(
    event: str,
    *,
    update=None,
    context=None,
    **fields: Any
) -> None:
    """
    JSONL аудит: пишет в logs/audit_YYYY-MM-DD.jsonl и logs/users/<uid>.jsonl
    """
    try:
        rec: dict[str, Any] = {
            "ts": _ts(),
            "event": event,
            **fields,
        }

        if update is not None:
            try:
                user = update.effective_user
                chat = update.effective_chat
                rec["user_id"] = getattr(user, "id", None)
                rec["username"] = getattr(user, "username", None)
                rec["chat_id"] = getattr(chat, "id", None)
            except Exception:
                pass

            try:
                if getattr(update, "message", None):
                    rec["message_id"] = update.message.message_id
                    rec["text"] = update.message.text
            except Exception:
                pass

            try:
                if getattr(update, "callback_query", None):
                    rec["callback_data"] = update.callback_query.data
                    rec["callback_message_id"] = update.callback_query.message.message_id
            except Exception:
                pass

        day = time.strftime("%Y-%m-%d", time.localtime(rec["ts"]))
        main_path = LOG_DIR / f"audit_{day}.jsonl"

        uid = rec.get("user_id")
        user_path = USERS_DIR / f"{uid}.jsonl" if uid else None

        line = json.dumps(rec, ensure_ascii=False) + "\n"

        async with _lock:
            await asyncio.to_thread(_append_line, main_path, line)
            if user_path:
                await asyncio.to_thread(_append_line, user_path, line)

    except Exception:
        # аудит никогда не должен ломать бота
        return
