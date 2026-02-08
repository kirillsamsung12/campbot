# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path
from typing import List, Optional, Literal, Dict, Any, Tuple

import httpx
from ollama_keypool import get_pool

BASE_DIR = Path(__file__).resolve().parent

# ============================================================
# 0) CONFIG
# ============================================================

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "https://api.ollama.com").rstrip("/")
MODEL = os.environ.get("OLLAMA_BLOCK_MODEL", "gpt-oss:120b")
TIMEOUT_S = float(os.environ.get("OLLAMA_BLOCK_TIMEOUT_S", "25.0"))

STATE_PATH = str(BASE_DIR / "ollama_key_state_engine.json")

# ВАЖНО: хранить ключи в коде небезопасно. Не коммить в git.
# Можно также задать через env OLLAMA_API_KEYS="k1,k2,k3"
API_KEYS = [
    "",
    "",
]

LIMIT_4H_MAX = 80
LIMIT_4H_WINDOW_S = 4 * 60 * 60
LIMIT_5D_MAX = 950
LIMIT_5D_WINDOW_S = 5 * 24 * 60 * 60
UNEXPECTED_429_COOLDOWN_S = 20 * 60

CONFIDENCE_MIN = 0.55
MAX_DIALOG_TURNS = 3


# ============================================================
# 1) BLOCKS (human-readable)
# ============================================================

class Block(str, Enum):
    TACTILE = "Тактильный контакт (тактилка)"
    INTRO_PRIMARY = "Знакомство: первичное"
    INTRO_REINFORCE = "Знакомство: закрепление"
    INTRO_DEEP = "Знакомство: углубленное"
    TEAM = "Командообразование"
    ROLES = "Выявление ролей/лидера"
    MIXER = "Миксеры"
    MIXER_ATTENTION = "Миксеры на внимание"
    PRANK = "Одноразовые игры (розыгрыши)"
    EMO_RELEASE = "Снятие эмоционального напряжения"
    HALL = "Игры с залом"
    QUIET = "Тихие игры / отрядки (в помещении)"
    BUS = "Игры в автобусе"
    GAGS = "Сквозняки / длительные механики"


# ============================================================
# 2) LLM context (no pydantic)
# ============================================================

_ALLOWED_SIGNALS = {"conflict", "fight", "gender_tension", "bored", "show_off", "waiting", "rain", "delay"}
_ALLOWED_LOCATION = {"dining_wait", "hall", "bus", "indoors", "outdoors", "unknown"}
_ALLOWED_TIMEHINT = {"start_block", "end_block", "after_lunch", "between", "unknown"}
_ALLOWED_PHASE = {"start", "mid", "end"}
_ALLOWED_AGE = {"junior", "middle", "senior"}




_ALLOWED_REQUESTED_BLOCK = {
    "tactile", "team", "leader",
    "intro", "intro_fix", "intro_deep",
    "mixer", "mixer_focus",
    "prank", "calm",
    "hall", "bus", "drafts",
}


# --- normalization helpers (added) ---
def _norm_text(s: str) -> str:
    s = (s or "").strip().lower().replace("ё", "е")
    s = " ".join(s.split())
    return s

_LOCATION_ALIASES = {
    "indoor": "indoors",
    "inside": "indoors",
    "outdoor": "outdoors",
    "outside": "outdoors",
    "corridor": "hall",
    "коридор": "hall",
}

_TIMEHINT_ALIASES = {
    "after lunch": "after_lunch",
    "after-lunch": "after_lunch",
    "после обеда": "after_lunch",
    "before bed": "end_block",
    "before_bed": "end_block",
    "evening": "end_block",
    "night": "end_block",
}

_PHASE_ALIASES = {
    "begin": "start",
    "beginning": "start",
    "middle": "mid",
    "finish": "end",
    "ending": "end",
}

_AGE_ALIASES = {
    "kids": "junior",
    "teen": "senior",
    "teens": "senior",
}

_SIGNAL_ALIASES = {
    "argument": "conflict",
    "tension": "conflict",
    "overexcited": "show_off",
    "queue": "waiting",
    "line": "waiting",
    "rainy": "rain",
}

_CANON_BLOCKS = {
    "icebreakers", "tactile", "quest", "team_quest", "campfire", "warm_up", "emotional_release"
}

def _norm_block(name: str) -> str | None:
    t = _norm_text(name)
    t2 = t.replace("_", " ")

    if not t:
        return None

    # already-done blocks (ru/en) -> canonical ids
    if t in _CANON_BLOCKS:
        return t

    if "знаком" in t or "icebreaker" in t2:
        return "icebreakers"

    if "такт" in t or "tactile" in t2:
        return "tactile"

    if "кост" in t or "campfire" in t2 or "bonfire" in t2:
        return "campfire"

    if "размин" in t or "разогрев" in t or t in ("warm up", "warm_up"):
        return "warm_up"

    if "эмоцион" in t:
        return "emotional_release"

    if "квест" in t or "quest" in t2:
        if "команд" in t or "team" in t2:
            return "team_quest"
        return "quest"

    return None

def _normalize_done_blocks(items: list[str] | None, tactile_flag: bool) -> list[str]:
    items = items or []
    out: list[str] = []
    for x in items:
        if not isinstance(x, str):
            continue
        n = _norm_block(x)
        if n:
            out.append(n)
        else:
            # оставляем очищенный текст (чтобы не терять инфу), но он не будет мешать canonical
            out.append(_norm_text(x))

    if tactile_flag and "tactile" not in out:
        out.append("tactile")

    # uniq preserve order
    seen = set()
    res = []
    for x in out:
        if not x or x in seen:
            continue
        seen.add(x)
        res.append(x)
    return res
# --- /normalization helpers ---

class BadLLMContext(Exception):
    pass


@dataclass
class LLMContext:
    day: Optional[int] = None
    week: Optional[int] = None
    phase: Optional[str] = None
    is_org_period: Optional[bool] = None

    age: Optional[str] = None
    age_years: Optional[int] = None


    requested_block: Optional[str] = None  # явный запрос пользователя (если был)

    location: str = "unknown"
    time_hint: str = "unknown"

    tactile_already_done: bool = False
    already_done_blocks: List[str] = None

    signals: List[str] = None
    need_interruptible: Optional[bool] = None

    confidence: float = 0.5

    needs_clarification: bool = False
    missing: List[str] = None
    clarifying_questions: List[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["already_done_blocks"] = d["already_done_blocks"] or []
        d["signals"] = d["signals"] or []
        d["missing"] = d["missing"] or []
        d["clarifying_questions"] = d["clarifying_questions"] or []
        return d

    @staticmethod
    def from_dict(obj: Dict[str, Any]) -> "LLMContext":
        if not isinstance(obj, dict):
            raise BadLLMContext("LLM output is not an object")

        def get_int(name: str, lo: int, hi: int) -> Optional[int]:
            v = obj.get(name)
            if v is None:
                return None
            try:
                iv = int(v)
            except Exception:
                return None
            if iv < lo or iv > hi:
                return None
            return iv

        def get_bool(name: str) -> Optional[bool]:
            v = obj.get(name)
            return v if isinstance(v, bool) else None

        def get_str_in(name: str, allowed: set[str], default: Optional[str]) -> Optional[str]:
            v = obj.get(name)
            if v is None:
                return default
            if not isinstance(v, str):
                return default

            v2 = _norm_text(v)

            # field-specific aliases
            if name == "location":
                v2 = _LOCATION_ALIASES.get(v2, v2)
            elif name == "time_hint":
                v2 = _TIMEHINT_ALIASES.get(v2, v2)
            elif name == "phase":
                v2 = _PHASE_ALIASES.get(v2, v2)
            elif name == "age":
                v2 = _AGE_ALIASES.get(v2, v2)

            return v2 if v2 in allowed else default

        def get_float01(name: str, default: float) -> float:
            v = obj.get(name)
            try:
                fv = float(v)
            except Exception:
                return default
            return 0.0 if fv < 0 else (1.0 if fv > 1 else fv)

        def get_list_str(name: str, allowed: Optional[set[str]] = None) -> List[str]:
            v = obj.get(name)
            if not isinstance(v, list):
                return []
            out: List[str] = []
            seen = set()
            for x in v:
                if not isinstance(x, str):
                    continue
                x2 = _norm_text(x)
                if not x2:
                    continue

                if name == "signals":
                    x2 = _SIGNAL_ALIASES.get(x2, x2)

                if allowed is not None and x2 not in allowed:
                    continue

                if x2 in seen:
                    continue
                seen.add(x2)
                out.append(x2)
            return out

        ctx = LLMContext(
            day=get_int("day", 1, 31),
            week=get_int("week", 1, 4),
            phase=get_str_in("phase", _ALLOWED_PHASE, None),
            is_org_period=get_bool("is_org_period"),

            age=get_str_in("age", _ALLOWED_AGE, None),
            age_years=get_int("age_years", 5, 18),

            requested_block=get_str_in("requested_block", _ALLOWED_REQUESTED_BLOCK, None),

            location=get_str_in("location", _ALLOWED_LOCATION, "unknown") or "unknown",
            time_hint=get_str_in("time_hint", _ALLOWED_TIMEHINT, "unknown") or "unknown",

            tactile_already_done=bool(obj.get("tactile_already_done") is True),
            already_done_blocks=get_list_str("already_done_blocks", None),

            signals=get_list_str("signals", _ALLOWED_SIGNALS),
            need_interruptible=get_bool("need_interruptible"),

            confidence=get_float01("confidence", 0.5),

            needs_clarification=bool(obj.get("needs_clarification") is True),
            missing=get_list_str("missing", None),
            clarifying_questions=get_list_str("clarifying_questions", None),
        )

        ctx.already_done_blocks = _normalize_done_blocks(ctx.already_done_blocks, ctx.tactile_already_done)

        if ctx.day is not None and ctx.is_org_period is None:
            ctx.is_org_period = (ctx.day <= 3)

        if ctx.age is None and ctx.age_years is not None:
            a = ctx.age_years
            if 6 <= a <= 8:
                ctx.age = "junior"
            elif 9 <= a <= 13:
                ctx.age = "middle"
            elif 14 <= a <= 17:
                ctx.age = "senior"

        return ctx


# ============================================================
# 3) Key manager (disk state)
# ============================================================

@dataclass
class KeyState:
    used_4h: int = 0
    win4h_start: float = 0.0
    used_5d: int = 0
    win5d_start: float = 0.0
    blocked_until: float = 0.0
    disabled: bool = False
    last_status: int = 0
    last_error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "KeyState":
        ks = KeyState()
        for k, v in (d or {}).items():
            if hasattr(ks, k):
                setattr(ks, k, v)
        return ks


class KeyManager:
    def __init__(self, keys: List[str], state_path: str):
        self.keys = keys
        self.state_path = state_path
        self.state: Dict[str, KeyState] = {k: KeyState() for k in keys}
        self._load()

    def _load(self):
        if not os.path.exists(self.state_path):
            return
        try:
            raw = json.loads(Path(self.state_path).read_text(encoding="utf-8"))
            for k, d in raw.items():
                if k in self.state:
                    self.state[k] = KeyState.from_dict(d)
        except Exception:
            pass

    def _save(self):
        try:
            raw = {k: st.to_dict() for k, st in self.state.items()}
            Path(self.state_path).write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _reset_windows(self, st: KeyState, now: float):
        if st.win4h_start <= 0 or now - st.win4h_start >= LIMIT_4H_WINDOW_S:
            st.win4h_start = now
            st.used_4h = 0
        if st.win5d_start <= 0 or now - st.win5d_start >= LIMIT_5D_WINDOW_S:
            st.win5d_start = now
            st.used_5d = 0

    def _quota_exhausted(self, st: KeyState, now: float) -> Tuple[bool, float]:
        self._reset_windows(st, now)
        reset = 0.0
        exhausted = False
        if st.used_4h >= LIMIT_4H_MAX:
            exhausted = True
            reset = max(reset, st.win4h_start + LIMIT_4H_WINDOW_S)
        if st.used_5d >= LIMIT_5D_MAX:
            exhausted = True
            reset = max(reset, st.win5d_start + LIMIT_5D_WINDOW_S)
        return exhausted, reset

    def get_next_key(self) -> Optional[str]:
        now = time.time()
        for k in self.keys:
            st = self.state[k]
            if st.disabled:
                continue
            self._reset_windows(st, now)
            if st.blocked_until and now < st.blocked_until:
                continue
            exhausted, reset = self._quota_exhausted(st, now)
            if exhausted:
                st.blocked_until = max(st.blocked_until, reset)
                continue
            return k
        return None

    def mark_request(self, key: str):
        now = time.time()
        st = self.state[key]
        self._reset_windows(st, now)
        st.used_4h += 1
        st.used_5d += 1
        self._save()

    def mark_response(self, key: str, status_code: int, err: str = ""):
        now = time.time()
        st = self.state[key]
        st.last_status = int(status_code or 0)
        st.last_error = (err or "")[:250]

        if status_code == 401:
            st.disabled = True
        elif status_code == 429:
            exhausted, reset = self._quota_exhausted(st, now)
            if exhausted:
                st.blocked_until = max(st.blocked_until, reset)
            else:
                st.blocked_until = max(st.blocked_until, now + UNEXPECTED_429_COOLDOWN_S)
        elif status_code == 403:
            # чаще модель premium/forbidden; ключ не убиваем
            st.blocked_until = max(st.blocked_until, now + 10 * 60)
        elif 500 <= status_code <= 599:
            st.blocked_until = max(st.blocked_until, now + 60)

        self._save()


# ============================================================
# 4) Prompts
# ============================================================

SYSTEM_PROMPT = """
Ты методист лагерных игр. Извлеки контекст из запроса и помоги выбрать БЛОК игр.

Верни СТРОГО валидный JSON (без текста вокруг). Если выбор блока очевиден или пользователь явно назвал блок — НЕ задавай уточняющих вопросов:
needs_clarification=false, clarifying_questions=[].

signals используй только из:
["conflict","fight","gender_tension","bored","show_off","waiting","rain","delay"].

Возраст:
junior=6-8, middle=9-13, senior=14-17.

location:
dining_wait, hall, bus, indoors, outdoors, unknown.
time_hint:
start_block, end_block, after_lunch, between, unknown.

tactile_already_done=true если явно сказано что тактилку уже делали/потактилились.
need_interruptible=true если ожидание/очередь/вот-вот позовут.
is_org_period=true если первые 3 дня. Если указан day, то is_org_period=(day<=3).
""".strip()

USER_SCHEMA_PROMPT = """
Верни JSON:
{
  "day": int|null,
  "week": int|null,
  "phase": "start"|"mid"|"end"|null,
  "is_org_period": bool|null,

  "age": "junior"|"middle"|"senior"|null,
  "age_years": int|null,

  "location": "dining_wait"|"hall"|"bus"|"indoors"|"outdoors"|"unknown",
  "time_hint": "start_block"|"end_block"|"after_lunch"|"between"|"unknown",

  "tactile_already_done": bool,
  "already_done_blocks": [string],

  "signals": [string],
  "need_interruptible": bool|null,

  "confidence": float,

  "needs_clarification": bool,
  "missing": [string],
  "clarifying_questions": [string]
}


Доп. поле:
- requested_block (optional): если человек явно просит блок (например: "тактилка", "командообразование", "миксер"),
  запиши сюда КОД блока из списка:
  tactile, team, leader, intro, intro_fix, intro_deep, mixer, mixer_focus, prank, calm, hall, bus, drafts.
  Если явного запроса нет — null.
""".strip()


def _clean_json_maybe(s: str) -> str:
    s = (s or "").strip()
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        return s[start:end + 1].strip()
    return s


# ============================================================
# 5) Rules: clarification policy + ordered plan
# ============================================================

@dataclass
class PlanItem:
    block: Block
    why: str
    notes: str = ""


def enforce_clarification_if_needed(ctx: LLMContext, query: str) -> LLMContext:
    """
    Политика уточнений:
    - Возраст важен почти всегда для выбора конкретной игры. Если возраста нет — спрашиваем (1 вопрос).
    - Но если пользователь явно пишет "возраст не важен/любой возраст" — не спрашиваем.
    - Если кейс очевидный (эмоционалка/автобус/очередь/конфликт/дождь/зал) или пользователь явно назвал блок,
      то НЕ задаём лишних вопросов (день/место/фаза), но возраст всё равно можем спросить.
    """
    q = (query or "").lower().replace("ё", "е")

    age_missing = (ctx.age is None and ctx.age_years is None)
    age_waived = bool(re.search(r"любой\s+возраст|возраст\s+не\s+важен|неважен\s+возраст|без\s+разницы\s+возраст", q))

    explicit_block = bool(re.search(
        r"(нужн\w*|надо|хочу|давай|провед\w*|сдела\w*).{0,25}"
        r"(тактилк\w*|тактил\w*|миксер\w*|командообраз\w*|лидер\w*|закреплен\w*|знакомств\w*|эмоционал\w*)",
        q
    ))

    obvious = bool(re.search(
        r"автобус\w*|едем.{0,20}автобус\w*|\bв автобус\w*|"
        r"\bзал\b|актов\w*|сцена|с залом|"
        r"столов\w*|очеред\w*|ожида\w*|жд[её]м|задерж\w*|"
        r"эмоционал\w*|снять\s+напряж|разрядк\w*|успокоить|"
        r"драк\w*|подрал\w*|конфликт\w*|два\s+лагеря|вражд\w*|"
        r"дожд\w*|отрядк\w*|\bтихо\b|тишин\w*|в помещении",
        q
    ))

    # 1) Если возраст отсутствует и не "отменён" пользователем — спрашиваем возраст (даже при очевидном кейсе)
    if age_missing and not age_waived:
        ctx.needs_clarification = True
        ctx.missing = ["age_group"]
        ctx.clarifying_questions = ["Какой возраст: младшие (6–8), средние (9–13) или старшие (14–17)?"]
        return ctx

    # 2) Если кейс очевиден/блок явно задан — больше ничего не уточняем
    if explicit_block or obvious:
        ctx.needs_clarification = False
        ctx.missing = []
        ctx.clarifying_questions = []
        ctx.confidence = max(float(ctx.confidence or 0.0), 0.85)
        return ctx

    # 3) Обычная логика уточнений
    missing = []
    if ctx.is_org_period is None and ctx.day is None and ctx.phase is None:
        missing.append("day_or_phase")
    if (ctx.location or "unknown") == "unknown":
        missing.append("location")

    must_ask = (float(ctx.confidence or 0.0) < CONFIDENCE_MIN) or (len(missing) >= 2) or ("day_or_phase" in missing)

    if must_ask:
        qs = []
        if "location" in missing:
            qs.append("Где вы сейчас: помещение/улица/зал/автобус/ожидание столовой?")
        if "day_or_phase" in missing:
            qs.append("Какой сейчас день смены (1–3 оргпериод или уже после)?")
        ctx.needs_clarification = True
        ctx.missing = missing
        ctx.clarifying_questions = qs[:3]

    return ctx


def build_plan(ctx: LLMContext, query: str, top_n: int = 6) -> List[PlanItem]:
    """
    Всегда стараемся вернуть список блоков в правильном порядке (для "Альтернативы").
    """
    q = (query or "").lower().replace("ё", "е")
    sig = set(ctx.signals or [])

    def uniq(items: List[PlanItem]) -> List[PlanItem]:
        seen = set()
        out = []
        for it in items:
            if it.block in seen:
                continue
            out.append(it)
            seen.add(it.block)
        return out

    # явные формулировки "уже потактилились" => тактилка была
    tactile_done = bool(ctx.tactile_already_done) or bool(re.search(r"потактили\w*|тактилк\w*\s+уже", q))
    after_lunch = (ctx.time_hint == "after_lunch") or ("после обеда" in q) or ("середина дня" in q)
    end_block = (ctx.time_hint == "end_block") or ("в конце блока" in q) or ("в конце" in q and "блок" in q)

    # 0) явный запрос блока: ставим его первым и даём правильные альтернативы
    if re.search(r"(нужн\w*|надо|хочу|давай).{0,25}(тактилк\w*|тактил\w*)", q):
        items = [
            PlanItem(Block.TACTILE, "Запрос: тактилка.", "Коротко, безопасно, добровольно."),
            PlanItem(Block.INTRO_REINFORCE, "Альтернатива: закрепление знакомства.", ""),
            PlanItem(Block.TEAM, "Альтернатива: командообразование (2–3 день).", ""),
            PlanItem(Block.MIXER, "Если нужен лёгкий формат — миксер.", ""),
        ]
        if tactile_done:
            items = [x for x in items if x.block != Block.TACTILE]
        return uniq(items)[:top_n]

    if re.search(r"(эмоционал\w*|снять\s+напряж|разрядк\w*|успокоить)", q):
        return uniq([
            PlanItem(Block.EMO_RELEASE, "Запрос/ситуация: снять эмоциональное напряжение.", "Вожатые НЕ играют вместе с детьми."),
            PlanItem(Block.QUIET, "После — тихая стабилизация.", ""),
            PlanItem(Block.MIXER_ATTENTION, "Альтернатива: внимание (если надо собраться).", ""),
        ])[:top_n]

    # 1) location-очевидные
    if (ctx.location == "bus") or re.search(r"автобус\w*|едем.{0,20}автобус\w*|\bв автобус\w*", q):
        return uniq([
            PlanItem(Block.BUS, "Автобус: игры в автобусе.", ""),
            PlanItem(Block.MIXER_ATTENTION, "Альтернатива: спокойные игры на внимание.", ""),
        ])[:top_n]

    if (ctx.location == "hall") or re.search(r"\bзал\b|актов\w*|сцена|с залом", q):
        return uniq([
            PlanItem(Block.HALL, "Зал: игры с залом.", ""),
            PlanItem(Block.MIXER, "Альтернатива: короткий миксер-затычка.", ""),
        ])[:top_n]

    waiting = (ctx.location == "dining_wait") or ("waiting" in sig) or ("delay" in sig) or re.search(r"столов\w*|очеред\w*|ожида\w*|жд[её]м|задерж\w*", q)
    if waiting:
        return [PlanItem(Block.MIXER, "Ожидание: миксер, который легко оборвать.", "Не prank и не внимание.")]

    rainy = ("rain" in sig) or (ctx.location == "indoors") or re.search(r"дожд\w*|отрядк\w*|\bтихо\b|тишин\w*|в помещении", q)
    if rainy:
        return uniq([
            PlanItem(Block.QUIET, "Дождь/отрядка: тихие игры/внимательность.", ""),
            PlanItem(Block.MIXER_ATTENTION, "Альтернатива: миксеры на внимание.", ""),
            PlanItem(Block.MIXER, "Если можно пошумнее — лёгкий миксер.", ""),
        ])[:top_n]

    conflict = ("fight" in sig) or ("conflict" in sig) or re.search(r"драк\w*|подрал\w*|конфликт\w*|два\s+лагеря|вражд\w*", q)
    if conflict:
        return uniq([
            PlanItem(Block.TEAM, "Конфликт: командообразование.", ""),
            PlanItem(Block.QUIET, "После всплеска — тихая стабилизация.", ""),
            PlanItem(Block.MIXER_ATTENTION, "Альтернатива: внимание (чтобы собрать).", ""),
        ])[:top_n]

    # 2) оргпериод по дням
    day = ctx.day
    is_org = ctx.is_org_period
    if is_org is None and day is not None:
        is_org = (day <= 3)

    plan: List[PlanItem] = []

    if is_org:
        d = day or 2  # если не знаем, чаще всего 2 день

        # если середина/конец блока — тактилка НЕ обязана быть первой рекомендацией
        allow_tactile_first = (not after_lunch) and (not end_block)

        if d == 1:
            if allow_tactile_first and not tactile_done:
                plan.append(PlanItem(Block.TACTILE, "1 день: начинаем с тактилки (если ещё не было).", ""))
            plan += [
                PlanItem(Block.INTRO_PRIMARY, "1 день: первичное знакомство (имена).", ""),
                PlanItem(Block.INTRO_DEEP, "1 день: углубленное знакомство.", ""),
                PlanItem(Block.INTRO_REINFORCE, "1 день: закрепление имён (если успевают).", ""),
                PlanItem(Block.MIXER, "Если нужно веселье/движ — миксер.", ""),
            ]
            if (not tactile_done) and (not allow_tactile_first):
                plan.append(PlanItem(Block.TACTILE, "Альтернатива: тактилка (если барьер высокий).", ""))

        elif d == 2:
            if allow_tactile_first and not tactile_done:
                plan.append(PlanItem(Block.TACTILE, "2 день: в начале блока тактилка (если ещё не было).", ""))
            plan += [
                PlanItem(Block.INTRO_REINFORCE, "2 день: закрепление знакомства (имена).", ""),
                PlanItem(Block.TEAM, "2 день: командообразование.", ""),
                PlanItem(Block.ROLES, "После команды: выявление лидера/ролей.", ""),
                PlanItem(Block.MIXER, "Если нужен лёгкий формат — миксер.", ""),
            ]
            if (not tactile_done) and (not allow_tactile_first):
                plan.append(PlanItem(Block.TACTILE, "Альтернатива: тактилка (если ещё не было в этом блоке).", ""))

        else:
            # 3 день
            if allow_tactile_first and not tactile_done:
                plan.append(PlanItem(Block.TACTILE, "3 день: в начале блока тактилка (если ещё не было).", ""))
            plan += [
                PlanItem(Block.TEAM, "3 день: командообразование (если есть время).", ""),
                PlanItem(Block.INTRO_REINFORCE, "3 день: закрепление знакомства.", ""),
                PlanItem(Block.INTRO_DEEP, "3 день: углубленное знакомство.", ""),
                PlanItem(Block.MIXER, "Если нужен лёгкий формат — миксер.", ""),
            ]
            if (not tactile_done) and (not allow_tactile_first):
                plan.append(PlanItem(Block.TACTILE, "Альтернатива: тактилка (если барьер ещё высокий).", ""))

        if tactile_done:
            plan = [x for x in plan if x.block != Block.TACTILE]

        return uniq(plan)[:top_n]

    # 3) после оргпериода
    plan = [
        PlanItem(Block.MIXER_ATTENTION, "После оргпериода: начинаем с игр на внимание.", ""),
        PlanItem(Block.MIXER, "Затем обычные миксеры.", ""),
        PlanItem(Block.PRANK, "Далее можно розыгрыши (если безопасно).", ""),
        PlanItem(Block.GAGS, "Позже можно сквозняки/длинные механики.", ""),
    ]
    return uniq(plan)[:top_n]


# ============================================================
# 6) LLM call
# ============================================================

async def call_ollama_chat_async(key: str, messages: List[Dict[str, str]], timeout_s: float) -> Tuple[int, str]:
    headers = {"Authorization": f"Bearer {key}"}
    payload = {
        "model": MODEL,
        "stream": False,
        "messages": messages,
        "options": {"temperature": 0.1},
    }
    timeout = httpx.Timeout(timeout_s, connect=8.0, read=timeout_s, write=8.0, pool=8.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(f"{OLLAMA_HOST}/api/chat", headers=headers, json=payload)
    status = r.status_code
    if status >= 400:
        return status, (r.text or "")
    data = r.json()
    return 200, ((data.get("message") or {}).get("content") or "")


# ============================================================
# 7) Engine
# ============================================================

@dataclass
class Session:
    session_id: str
    turns: int
    transcript: List[str]


class CampGameEngine:
    def __init__(self):
        self.pool = get_pool()
        self.sessions: Dict[str, Session] = {}

    def _make_messages(self, transcript: List[str]) -> List[Dict[str, str]]:
        dialogue_text = "\n".join([f"- {t}" for t in transcript]).strip()
        user_content = f"Диалог (что известно):\n{dialogue_text}\n\n{USER_SCHEMA_PROMPT}"
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]
    async def _llm_extract_context(self, transcript: List[str]) -> LLMContext:
        messages = self._make_messages(transcript)
        payload = {
            "model": MODEL,
            "messages": messages,
            "stream": False,
            "options": {"temperature": 0.1},
        }

        status, resp = await self.pool.post_chat(payload, timeout=TIMEOUT_S)
        if status >= 400:
            err = (resp.get("error") if isinstance(resp, dict) else None) or str(resp)[:200]
            raise RuntimeError(f"OLLAMA chat failed status={status} err={err}")

        # content
        msg = (resp.get("message") or {}) if isinstance(resp, dict) else {}
        content = (msg.get("content") or "") if isinstance(msg, dict) else ""
        clean = _clean_json_maybe(content)
        obj = json.loads(clean)
        return LLMContext.from_dict(obj)


    async def start(self, query: str, session_id: Optional[str] = None) -> Dict[str, Any]:
        if not session_id:
            session_id = f"sess_{int(time.time()*1000)}"

        sess = self.sessions.get(session_id)
        if not sess:
            sess = Session(session_id=session_id, turns=0, transcript=[query])
            self.sessions[session_id] = sess
        else:
            sess.transcript.append(query)

        t0 = time.time()

        try:
            ctx = await self._llm_extract_context(sess.transcript)
            ctx = enforce_clarification_if_needed(ctx, query)

            if ctx.needs_clarification and sess.turns < MAX_DIALOG_TURNS:
                sess.turns += 1
                return {
                    "type": "questions",
                    "mode": "llm",
                    "session_id": session_id,
                    "context": ctx.to_dict(),
                    "questions": (ctx.clarifying_questions or [])[:3],
                    "latency_s": round(time.time() - t0, 3),
                }

            plan = build_plan(ctx, query, top_n=6)
            return {
                "type": "plan",
                "mode": "llm+rules",
                "session_id": session_id,
                "context": ctx.to_dict(),
                "plan": [{"block": p.block.value, "why": p.why, "notes": p.notes} for p in plan],
                "latency_s": round(time.time() - t0, 3),
            }

        except TimeoutError:
            # fallback: минимальный безопасный план
            plan = [PlanItem(Block.MIXER, "Fallback: универсальный миксер.", "")]
            return {
                "type": "plan",
                "mode": "fallback_timeout",
                "session_id": session_id,
                "plan": [{"block": p.block.value, "why": p.why, "notes": p.notes} for p in plan],
                "latency_s": round(time.time() - t0, 3),
            }
        except Exception as e:
            plan = [PlanItem(Block.MIXER, "Fallback: универсальный миксер.", "")]
            return {
                "type": "plan",
                "mode": "fallback_error",
                "session_id": session_id,
                "error": str(e),
                "plan": [{"block": p.block.value, "why": p.why, "notes": p.notes} for p in plan],
                "latency_s": round(time.time() - t0, 3),
            }


# ============================================================
# 8) Adapter to campbot codes
# ============================================================

BLOCK_MAP = {
    Block.TACTILE.value: "tactile",
    Block.INTRO_PRIMARY.value: "intro",
    Block.INTRO_REINFORCE.value: "intro_fix",
    Block.INTRO_DEEP.value: "intro_deep",
    Block.TEAM.value: "team",
    Block.ROLES.value: "leader",
    Block.MIXER.value: "mixer",
    Block.MIXER_ATTENTION.value: "mixer_focus",
    Block.PRANK.value: "prank",
    Block.EMO_RELEASE.value: "calm",
    Block.HALL.value: "hall",
    Block.QUIET.value: "mixer_focus",
    Block.BUS.value: "bus",
    Block.GAGS.value: "drafts",
}

LOC_TO_PLACE = {
    "hall": "hall",
    "bus": "bus",
    "indoors": "room",
    "outdoors": "outdoor",
    "dining_wait": None,
    "unknown": None,
}


def llm_result_to_decision(resp: Dict[str, Any]) -> Tuple[Optional[str], dict]:
    slots: dict = {}
    ctx = (resp.get("context") or {})

    # age
    if ctx.get("age") in ("junior", "middle", "senior"):
        slots["age_group"] = ctx["age"]

    # day/org
    if isinstance(ctx.get("day"), int):
        slots["day"] = ctx["day"]
        if ctx["day"] >= 4:
            slots["org_period_done"] = "yes"
    if ctx.get("is_org_period") is True:
        slots.setdefault("org_period_done", "no")
    if ctx.get("is_org_period") is False:
        slots["org_period_done"] = "yes"

    # place
    loc = ctx.get("location") or "unknown"
    place = LOC_TO_PLACE.get(loc)
    if place:
        slots["place"] = place

    # quiet
    signals = ctx.get("signals") or []
    if loc == "indoors" or ("rain" in signals):
        slots["quiet"] = True

    # tactile done
    if ctx.get("tactile_already_done") is True:
        slots["tactile_done"] = "yes"

    excludes = set()
    if loc == "dining_wait" or ("waiting" in signals) or ("delay" in signals):
        excludes.update({"prank", "mixer_focus"})
    if ctx.get("tactile_already_done") is True:
        excludes.add("tactile")

    plan = resp.get("plan") or []
    mapped: list[str] = []
    for step in plan:
        code = BLOCK_MAP.get(step.get("block", ""))
        if code:
            mapped.append(code)

    block_hint = mapped[0] if mapped else None

    related: list[str] = []
    for b in mapped[1:]:
        if b and b != block_hint and b not in related and b not in excludes:
            related.append(b)

    # если план почему-то дал 1 блок — добавим дефолтные альтернативы
    RELATED_DEFAULT_CODE = {
        "tactile": ["intro_fix", "team", "mixer"],
        "intro": ["intro_fix", "mixer"],
        "intro_fix": ["team", "leader", "mixer"],
        "intro_deep": ["intro_fix", "team", "calm"],
        "team": ["leader", "intro_fix", "calm"],
        "leader": ["team", "intro_fix"],
        "calm": ["mixer_focus", "team"],
        "mixer": ["mixer_focus", "prank"],
        "mixer_focus": ["mixer"],
        "prank": ["mixer"],
        "hall": ["mixer"],
        "bus": ["mixer_focus", "mixer"],
        "drafts": ["mixer"],
    }
    if not related and block_hint:
        for b in RELATED_DEFAULT_CODE.get(block_hint, []):
            if b and b != block_hint and b not in related and b not in excludes:
                related.append(b)

    slots["exclude_blocks"] = sorted(excludes)
    slots["related_hints"] = related[:6]
    return block_hint, slots
