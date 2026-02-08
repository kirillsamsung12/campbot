"""
Typing indicator с graceful shutdown.
"""
from __future__ import annotations

import asyncio
from telegram.constants import ChatAction


async def _typing_worker(bot, chat_id: int, stop: asyncio.Event, interval: float = 4.0) -> None:
    """Отправляет typing каждые interval секунд, пока не установлен stop."""
    while not stop.is_set():
        try:
            await bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
        except asyncio.CancelledError:
            # Graceful shutdown — просто выходим
            return
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            # Graceful shutdown
            return


async def run_with_typing(bot, chat_id: int, awaitable, timeout: float | None = None):
    """
    Показывает 'typing...' пока выполняется awaitable.
    Если timeout задан — обрывает ожидание по таймауту.
    """
    stop = asyncio.Event()
    task = asyncio.create_task(_typing_worker(bot, chat_id, stop))
    try:
        if timeout is not None:
            return await asyncio.wait_for(awaitable, timeout=timeout)
        return await awaitable
    except asyncio.CancelledError:
        # Пробрасываем CancelledError, но сначала останавливаем worker
        raise
    except asyncio.TimeoutError:
        # Timeout — возвращаем None
        return None
    finally:
        stop.set()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
