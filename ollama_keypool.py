# -*- coding: utf-8 -*-
"""
Unified Ollama key pool:
- rotation (round-robin)
- shared state in ollama_keys_state.json
- rate-limit memory (timestamps)
- network concurrency limit (OLLAMA_CONCURRENCY)
- usage accounting (tokens/estimates) via ollama_usage.record_usage
"""

from __future__ import annotations

import os
import time
import json
import hashlib
import asyncio
import logging
from pathlib import Path
from typing import Optional, Tuple

import httpx
from dotenv import load_dotenv

from config import OLLAMA_MAX_4H, OLLAMA_WIN_4H, OLLAMA_MAX_5D, OLLAMA_WIN_5D
from ollama_usage import record_usage

log = logging.getLogger("ollama.keypool")

BASE_DIR = Path(__file__).resolve().parent
STATE_PATH = BASE_DIR / "ollama_keys_state.json"

_NET_SEM = asyncio.Semaphore(max(1, int(os.environ.get("OLLAMA_CONCURRENCY", "2"))))


def _now_ts() -> int:
    return int(time.time())


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def _load_env() -> None:
    load_dotenv(BASE_DIR / ".env", override=True)


def _load_keys() -> list[str]:
    _load_env()

    # основной вариант: список ключей
    raw = (os.environ.get("OLLAMA_API_KEYS") or "").strip()

    # cloud-документация обычно даёт один ключ в OLLAMA_API_KEY
    if not raw:
        raw = (os.environ.get("OLLAMA_API_KEY") or "").strip()

    if not raw:
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


    # основной вариант: список ключей
    raw = (os.environ.get("OLLAMA_API_KEYS") or "").strip()

    # cloud-документация обычно даёт один ключ в OLLAMA_API_KEY
    if not raw:
        raw = (os.environ.get("OLLAMA_API_KEY") or "").strip()

    if not raw:
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


def _load_state() -> dict:
    if not STATE_PATH.exists():
        return {"keys": {}, "rr": 0}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"keys": {}, "rr": 0}


def _save_state(st: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_PATH)


def _prune_ts(ts: list[int], now: int) -> list[int]:
    cutoff = now - OLLAMA_WIN_5D
    return sorted([t for t in (ts or []) if t >= cutoff])


def _count_in_window(ts: list[int], now: int, window: int) -> int:
    cutoff = now - window
    return sum(1 for t in ts if t >= cutoff)


class OllamaKeyPool:
    def __init__(self):
        self._lock = asyncio.Lock()
        self._keys = _load_keys()
        self._fps = [_fingerprint(k) for k in self._keys]
        self._state = _load_state()
        self._state.setdefault("keys", {})
        self._state.setdefault("rr", 0)

        for fp in self._fps:
            self._state["keys"].setdefault(fp, {
                "disabled": False,
                "blocked_until": 0,
                "blocked_reason": None,
                "ts": [],
            })
        _save_state(self._state)

    def host(self) -> str:
        _load_env()
        host = (
            os.environ.get("OLLAMA_BASE_URL")
            or os.environ.get("OLLAMA_HOST")
            or "https://ollama.com"
        ).strip()

        if not host.startswith("http://") and not host.startswith("https://"):
            host = "https://" + host

        return host.rstrip("/")

    def _key_by_fp(self, fp: str) -> Optional[str]:
        for k in self._keys:
            if _fingerprint(k) == fp:
                return k
        return None

    def _recompute_blocks(self, rec: dict, now: int) -> None:
        ts = _prune_ts(rec.get("ts") or [], now)
        rec["ts"] = ts

        # 5d limit
        if len(ts) >= OLLAMA_MAX_5D:
            unblock = ts[0] + OLLAMA_WIN_5D
            rec["blocked_until"] = max(rec.get("blocked_until") or 0, unblock)
            rec["blocked_reason"] = "limit_5d"
            return

        # 4h limit
        c4 = _count_in_window(ts, now, OLLAMA_WIN_4H)
        if c4 >= OLLAMA_MAX_4H:
            recent = [t for t in ts if t >= now - OLLAMA_WIN_4H]
            if recent:
                unblock = recent[0] + OLLAMA_WIN_4H
                rec["blocked_until"] = max(rec.get("blocked_until") or 0, unblock)
                rec["blocked_reason"] = "limit_4h"
            return

        if now >= (rec.get("blocked_until") or 0):
            rec["blocked_reason"] = None

    def _is_available(self, rec: dict, now: int) -> bool:
        if rec.get("disabled"):
            return False
        return now >= (rec.get("blocked_until") or 0)

    async def _pick_fp(self) -> str:
        async with self._lock:
            now = _now_ts()
            for fp in self._fps:
                self._recompute_blocks(self._state["keys"][fp], now)
            _save_state(self._state)

            if not self._keys:
                raise RuntimeError("No OLLAMA_API_KEYS configured")

            rr = self._state.get("rr", 0) % len(self._fps)
            for attempt in range(len(self._fps)):
                idx = (rr + attempt) % len(self._fps)
                fp = self._fps[idx]
                rec = self._state["keys"][fp]
                if self._is_available(rec, now):
                    return fp

        raise RuntimeError("All keys unavailable (blocked/disabled)")

    async def _note_ts(self, fp: str) -> None:
        async with self._lock:
            now = _now_ts()
            rec = self._state["keys"].get(fp)
            if not rec:
                return
            rec["ts"] = _prune_ts(rec.get("ts") or [], now)
            rec["ts"].append(now)
            rec["ts"].sort()
            _save_state(self._state)

    async def _block(self, fp: str, reason: str, seconds: int) -> None:
        async with self._lock:
            now = _now_ts()
            rec = self._state["keys"].get(fp)
            if not rec:
                return
            rec["blocked_reason"] = reason
            rec["blocked_until"] = max(rec.get("blocked_until") or 0, now + int(seconds))
            _save_state(self._state)

    async def _disable(self, fp: str, reason: str) -> None:
        async with self._lock:
            rec = self._state["keys"].get(fp)
            if not rec:
                return
            rec["disabled"] = True
            rec["blocked_reason"] = reason
            rec["blocked_until"] = 10**18
            _save_state(self._state)

    async def _advance_rr(self, fp: str) -> None:
        async with self._lock:
            if fp in self._fps:
                idx = self._fps.index(fp)
                self._state["rr"] = (idx + 1) % len(self._fps)
                _save_state(self._state)

    async def post_chat(self, payload: dict, timeout: float = 25.0) -> Tuple[int, dict]:
        """
        POST /api/chat with shared keys + shared usage accounting.
        Returns (status, response_json_dict)
        """
        if not self._keys:
            raise RuntimeError("No OLLAMA_API_KEYS configured")

        url = self.host() + "/api/chat"
        http_timeout = httpx.Timeout(timeout=timeout, connect=8.0, read=timeout, write=8.0, pool=8.0)

        last_err: Optional[Exception] = None

        # try each key at most once
        for _ in range(max(1, len(self._fps))):
            fp = await self._pick_fp()
            key = self._key_by_fp(fp)
            if not key:
                await self._block(fp, "no_key", 60)
                await self._advance_rr(fp)
                continue

            headers = {"Authorization": f"Bearer {key}"}

            try:
                async with _NET_SEM:
                    async with httpx.AsyncClient(timeout=http_timeout) as client:
                        r = await client.post(url, headers=headers, json=payload)

                status = r.status_code
                try:
                    data = r.json()
                except Exception:
                    data = {"_raw": r.text}

                # count request in windows
                await self._note_ts(fp)

                # usage accounting (tokens exact if present, else estimate)
                try:
                    await record_usage(
                        fp=fp,
                        model=str(payload.get("model", "")),
                        status=status,
                        payload=payload,
                        resp=data if isinstance(data, dict) else {}
                    )
                except Exception:
                        log.exception('record_usage failed')

                if status == 401:
                    await self._disable(fp, "unauthorized_401")
                    last_err = RuntimeError("401 unauthorized")
                    await self._advance_rr(fp)
                    continue

                if status == 403:
                    # model forbidden/premium: ключ норм, просто эта модель недоступна
                    # НЕ блокируем ключ, чтобы можно было пробовать следующую модель.
                    return status, data

                if status == 429:
                    await self._block(fp, "rate_429", 15 * 60)
                    last_err = RuntimeError("429 rate limited")
                    await self._advance_rr(fp)
                    continue

                if 500 <= status <= 599:
                    await self._block(fp, f"server_{status}", 60)
                    last_err = RuntimeError(f"{status} server error")
                    await self._advance_rr(fp)
                    continue

                await self._advance_rr(fp)
                return status, data

            except httpx.TimeoutException as e:
                last_err = e
                await self._block(fp, "timeout", 60)
                await self._advance_rr(fp)
                continue
            except Exception as e:
                last_err = e
                await self._block(fp, "net_error", 120)
                await self._advance_rr(fp)
                continue

        raise RuntimeError(f"All keys unavailable. last_err={last_err}")


# --- singleton pool (shared across LLM + AI hooks) ---
_POOL_SINGLETON: OllamaKeyPool | None = None

def get_pool() -> OllamaKeyPool:
    global _POOL_SINGLETON
    if _POOL_SINGLETON is None:
        _POOL_SINGLETON = OllamaKeyPool()
    return _POOL_SINGLETON
