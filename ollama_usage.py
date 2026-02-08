# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
STATE_PATH = BASE_DIR / "ollama_usage_state.json"
_lock = asyncio.Lock()

def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))

def _safe_load() -> dict:
    if not STATE_PATH.exists():
        return {"days": {}}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"days": {}}

def _safe_save(st: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_PATH)

def _extract_usage(resp: dict) -> Tuple[Optional[int], Optional[int], str]:
    """
    Возвращает (prompt_tokens, completion_tokens, mode)
    mode: "exact" | "estimate" | "none"
    """
    if not isinstance(resp, dict):
        return None, None, "none"

    # 1) OpenAI-style usage
    u = resp.get("usage")
    if isinstance(u, dict):
        pt = u.get("prompt_tokens")
        ct = u.get("completion_tokens")
        if isinstance(pt, int) and isinstance(ct, int):
            return pt, ct, "exact"

    # 2) Ollama-style counts (часто на локальном Ollama)
    pt = resp.get("prompt_eval_count")
    ct = resp.get("eval_count")
    if isinstance(pt, int) and isinstance(ct, int):
        return pt, ct, "exact"

    return None, None, "none"

def _estimate_tokens(text: str) -> int:
    """
    Грубая оценка токенов по длине текста (рус/анг).
    Лучше, чем ничего. Примерно 1 токен ~ 3.5-4 символа.
    """
    if not text:
        return 0
    return max(1, int(len(text) / 4))

def _messages_to_text(payload: dict) -> str:
    msgs = payload.get("messages") or []
    parts = []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, str) and c:
            parts.append(c)
    return "\n".join(parts)

def _resp_to_text(resp: dict) -> str:
    msg = (resp.get("message") or {}) if isinstance(resp, dict) else {}
    c = msg.get("content")
    return c if isinstance(c, str) else ""

async def record_usage(*, fp: str, model: str, status: int, payload: dict, resp: dict) -> None:
    """
    Единый учёт: requests + tokens (если есть).
    Пишем агрегированно по дням и по fp.
    """
    ts = time.time()
    day = _day(ts)

    prompt_tokens, completion_tokens, mode = _extract_usage(resp)

    # если usage не дали — оценим
    if prompt_tokens is None or completion_tokens is None:
        pt_est = _estimate_tokens(_messages_to_text(payload))
        ct_est = _estimate_tokens(_resp_to_text(resp))
        prompt_tokens = pt_est
        completion_tokens = ct_est
        mode = "estimate"

    async with _lock:
        st = await asyncio.to_thread(_safe_load)
        days = st.setdefault("days", {})
        drec = days.setdefault(day, {"total_requests": 0, "total_prompt_tokens": 0, "total_completion_tokens": 0, "mode": mode, "by_fp": {}})
        drec["total_requests"] = int(drec.get("total_requests", 0)) + 1
        drec["total_prompt_tokens"] = int(drec.get("total_prompt_tokens", 0)) + int(prompt_tokens or 0)
        drec["total_completion_tokens"] = int(drec.get("total_completion_tokens", 0)) + int(completion_tokens or 0)
        # сохраняем самый "точный" режим дня, если где-то было exact
        if drec.get("mode") != "exact" and mode == "exact":
            drec["mode"] = "exact"

        by = drec.setdefault("by_fp", {})
        frec = by.setdefault(fp, {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "models": {}})
        frec["requests"] += 1
        frec["prompt_tokens"] += int(prompt_tokens or 0)
        frec["completion_tokens"] += int(completion_tokens or 0)
        mm = frec.setdefault("models", {})
        mm[model] = int(mm.get(model, 0)) + 1

        
        # --- store per-request events for rolling windows (4h/5d) ---
        events = st.setdefault("events", [])
        events.append({
            "ts": ts,
            "fp": fp,
            "model": model,
            "status": status,
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
            "mode": mode,
        })

        # prune: keep only last 7 days and cap length
        cutoff = ts - 7 * 24 * 3600
        # prune: keep only last 7 days and cap length
        cutoff = ts - 7 * 24 * 3600
        pruned = [e for e in events if float(e.get("ts", 0) or 0) >= cutoff]
        if len(pruned) > 20000:
            pruned = pruned[-20000:]
        st["events"] = pruned

        await asyncio.to_thread(_safe_save, st)
