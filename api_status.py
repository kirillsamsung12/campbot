# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import json
import time
from pathlib import Path
from collections import defaultdict
from typing import Any, Tuple

BASE_DIR = Path(__file__).resolve().parent
USAGE_PATH = BASE_DIR / "ollama_usage_state.json"
KEYS_PATH = BASE_DIR / "ollama_keys_state.json"

WIN_4H = 4 * 60 * 60
WIN_5D = 5 * 24 * 60 * 60

SESSION_LIMIT = int(os.environ.get("OLLAMA_SESSION_TOKEN_LIMIT", "5000000"))
WEEK_LIMIT = int(os.environ.get("OLLAMA_WEEK_TOKEN_LIMIT", "10000000"))

def _now() -> float:
    return time.time()

def _fmt_dt(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))

def _safe_load(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

def _pct(used: int, limit: int) -> float:
    if limit <= 0:
        return 0.0
    return (used / limit) * 100.0

def _fmt_pct(x: float) -> str:
    return f"{x:.2f}%"

def _sum_window(events: list[dict], sec: int, now: float) -> Tuple[int,int,int,dict, float]:
    """
    returns: (req, prompt_tokens, completion_tokens, by_fp, earliest_ts_in_window)
    """
    pt = ct = req = 0
    by_fp = defaultdict(lambda: {"req": 0, "pt": 0, "ct": 0})
    cutoff = now - sec
    earliest = 0.0

    for e in events:
        ts = float(e.get("ts", 0) or 0)
        if ts < cutoff:
            continue
        if earliest == 0.0 or ts < earliest:
            earliest = ts

        fp = str(e.get("fp") or "?")
        req += 1
        p = int(e.get("prompt_tokens") or 0)
        c = int(e.get("completion_tokens") or 0)
        pt += p
        ct += c
        by_fp[fp]["req"] += 1
        by_fp[fp]["pt"] += p
        by_fp[fp]["ct"] += c

    return req, pt, ct, by_fp, earliest

def _reset_in(now: float, earliest_ts: float, window_sec: int) -> int:
    """
    Приблизительный reset time: window - (now - earliest event).
    Это оценка для rolling-window, но удобно для ориентира.
    """
    if not earliest_ts:
        return 0
    return max(0, int(window_sec - (now - earliest_ts)))

def get_api_status_text() -> str:
    now = _now()
    out = []
    out.append("📊 Ollama API — единая статистика (по токенам)")
    out.append(f"🕒 {_fmt_dt(now)}")
    out.append("")
    out.append(f"Лимиты (твои):")
    out.append(f"  • Session: {SESSION_LIMIT:,} токенов / 4 часа".replace(",", " "))
    out.append(f"  • Weekly:  {WEEK_LIMIT:,} токенов / 5 дней".replace(",", " "))
    out.append("")

    usage = _safe_load(USAGE_PATH) or {}
    events = usage.get("events") or []
    if not events:
        out.append("Нет usage events (ollama_usage_state.json пуст или отсутствует).")
        return "\n".join(out)

    r4, p4, c4, by4, e4 = _sum_window(events, WIN_4H, now)
    r5, p5, c5, by5, e5 = _sum_window(events, WIN_5D, now)
    t4 = p4 + c4
    t5 = p5 + c5

    rem4 = max(0, SESSION_LIMIT - t4)
    rem5 = max(0, WEEK_LIMIT - t5)

    out.append("1) Окна (last 4h / last 5d):")
    out.append(f"  • last 4h: req={r4}  prompt={p4}  completion={c4}  total={t4}")
    out.append(f"            used={_fmt_pct(_pct(t4, SESSION_LIMIT))}  remaining={rem4}")
    out.append(f"            reset~in {_reset_in(now, e4, WIN_4H)}s (оценка)")
    out.append("")
    out.append(f"  • last 5d: req={r5}  prompt={p5}  completion={c5}  total={t5}")
    out.append(f"            used={_fmt_pct(_pct(t5, WEEK_LIMIT))}  remaining={rem5}")
    out.append(f"            reset~in {_reset_in(now, e5, WIN_5D)}s (оценка)")
    out.append("")

    # key state info
    st = _safe_load(KEYS_PATH) or {}
    keys = (st.get("keys") or {}) if isinstance(st, dict) else {}
    if keys:
        out.append("2) По ключам (fp): токены/req в окнах + состояние")
        for fp, rec in keys.items():
            disabled = bool(rec.get("disabled", False))
            blocked_until = float(rec.get("blocked_until", 0) or 0)
            reason = rec.get("blocked_reason")
            bu = ""
            if blocked_until and blocked_until > now:
                bu = f" blocked_for={int(blocked_until-now)}s"
            w4 = by4.get(fp, {"req": 0, "pt": 0, "ct": 0})
            w5 = by5.get(fp, {"req": 0, "pt": 0, "ct": 0})
            out.append(
                f"  - fp={fp} | 4h:req={w4['req']} tok={w4['pt']+w4['ct']} "
                f"| 5d:req={w5['req']} tok={w5['pt']+w5['ct']} "
                f"| disabled={disabled} reason={reason}{bu}"
            )
    else:
        out.append("2) Ключи: state file not found/empty (ollama_keys_state.json)")

    mode = usage.get("days", {}).get(time.strftime("%Y-%m-%d", time.localtime(now)), {}).get("mode")
    if mode:
        out.append("")
        out.append(f"Примечание: mode={mode} (exact если API отдаёт eval_count, иначе estimate).")

    return "\n".join(out)
