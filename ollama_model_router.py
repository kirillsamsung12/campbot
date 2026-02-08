"""
Роутер моделей Ollama с фолбэком.

Фиксы:
- НЕ держим общий lock на время сетевого запроса (иначе все AI-запросы сериализуются).
- 403 считаем проблемой МОДЕЛИ (premium/forbidden) и блокируем модель надолго.
"""
import time
import json
import asyncio
import logging
from pathlib import Path
from typing import Optional

from ollama_keypool import get_pool

log = logging.getLogger("ollama.router")

BASE_DIR = Path(__file__).resolve().parent
MODELS_STATE_PATH = BASE_DIR / "ollama_models_state.json"


def _now_ts() -> int:
    return int(time.time())


def _load_state() -> dict:
    if not MODELS_STATE_PATH.exists():
        return {"models": {}}
    try:
        return json.loads(MODELS_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"models": {}}


def _save_state(st: dict) -> None:
    tmp = MODELS_STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(MODELS_STATE_PATH)


def _is_model_available(st: dict, model: str, now: int) -> bool:
    rec = (st.get("models") or {}).get(model) or {}
    return now >= (rec.get("blocked_until") or 0)


def _block_model(st: dict, model: str, seconds: int, reason: str) -> None:
    st.setdefault("models", {})
    st["models"][model] = {
        "blocked_until": _now_ts() + int(seconds),
        "reason": reason,
        "ts": _now_ts(),
    }


def _extract_content(resp_json: dict) -> str:
    msg = resp_json.get("message") or {}
    return (msg.get("content") or "").strip()


def _err_text(resp_json: dict) -> str:
    return (resp_json.get("error") or resp_json.get("_raw") or "").lower()


def _is_model_problem(status: int, resp_json: dict) -> bool:
    # В Ollama Cloud 403 часто означает: модель запрещена (premium)
    if status == 403:
        return True

    if status in (404, 400):
        err = _err_text(resp_json)
        if any(x in err for x in ("model", "not found", "does not exist", "unavailable")):
            return True

    return False


def _is_transient_problem(status: int, resp_json: dict) -> bool:
    if status >= 500:
        return True
    err = _err_text(resp_json)
    if any(x in err for x in ("overload", "timeout", "temporarily", "try again", "rate")):
        return True
    return False


class OllamaModelRouter:
    """
    Роутер, который пробует модели по списку с фолбэком.
    """

    def __init__(self):
        self.pool = get_pool()
        self._state_lock = asyncio.Lock()

    async def _get_state(self) -> dict:
        async with self._state_lock:
            st = _load_state()
            st.setdefault("models", {})
            return st

    async def _save_state_locked(self, st: dict) -> None:
        async with self._state_lock:
            _save_state(st)

    async def _block(self, model: str, seconds: int, reason: str) -> None:
        async with self._state_lock:
            st = _load_state()
            st.setdefault("models", {})
            _block_model(st, model, seconds=seconds, reason=reason)
            _save_state(st)

    async def chat(
        self,
        messages: list[dict],
        models: list[str],
        temperature: float = 0.85,
        timeout: float = 20.0,
    ) -> Optional[str]:
        """
        Отправляет запрос, пробуя модели по списку.

        Returns:
            Текст ответа или None при неудаче.
        """
        if not models:
            raise ValueError("models list is empty")

        # проверка доступности модели — под lock, сетевой вызов — без lock
        last_err = None

        for model in models:
            st = await self._get_state()
            now = _now_ts()
            if not _is_model_available(st, model, now):
                continue

            payload = {
                "model": model,
                "messages": messages,
                "stream": False,
                "options": {"temperature": temperature},
            }

            try:
                status, resp = await self.pool.post_chat(payload, timeout=timeout)
            except RuntimeError as e:
                last_err = e
                break

            # 403/premium -> блокируем модель надолго
            if _is_model_problem(status, resp):
                sec = 24 * 3600 if status == 403 else 6 * 3600
                await self._block(model, seconds=sec, reason=f"model_problem_{status}")
                last_err = (status, resp)
                continue

            if status == 429:
                # мягко: блок модели на пару минут, чтобы дать шанс следующей
                await self._block(model, seconds=120, reason="rate_429")
                last_err = (status, resp)
                continue

            if _is_transient_problem(status, resp):
                await self._block(model, seconds=10 * 60, reason="transient_error")
                last_err = (status, resp)
                continue

            if status >= 400:
                last_err = (status, resp)
                continue

            text = _extract_content(resp)
            if text:
                return text

            last_err = (status, resp)

        log.warning("OllamaModelRouter.chat: no result. last_err=%r", last_err)
        return None
