import os, json, asyncio, time, hashlib
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(".env", override=True)

from llm_block_engine import CampGameEngine, llm_result_to_decision
from selection import select_games
from ollama_ai_hooks import generate_ai_hook

USAGE = Path("ollama_usage_state.json")

ROUNDS = 10
SLEEP_BETWEEN = 2.0

QUERY = (
    "2 день смены (оргпериод), 10 лет, на улице, после обеда, "
    "цель: командообразование, тактилка была утром."
)

AI_MODEL = (os.environ.get("OLLAMA_AI_MODEL") or os.environ.get("OLLAMA_BLOCK_MODEL") or "gpt-oss:120b").strip()
FORCE_KEY = (os.environ.get("OLLAMA_API_KEY_FORCE") or "").strip()

def fp_of_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]

FORCE_FP = fp_of_key(FORCE_KEY) if FORCE_KEY else None

def load_usage():
    if not USAGE.exists():
        return {"events": []}
    return json.loads(USAGE.read_text(encoding="utf-8"))

def filter_fp(events, fp):
    if not fp:
        return list(events)
    return [e for e in events if e.get("fp") == fp]

def tok(e):
    return int(e.get("prompt_tokens", 0)) + int(e.get("completion_tokens", 0))

def sum_tokens(events):
    pt = sum(int(e.get("prompt_tokens",0)) for e in events)
    ct = sum(int(e.get("completion_tokens",0)) for e in events)
    return pt, ct, pt+ct

async def one_round(i: int, engine: CampGameEngine):
    # 1) LLM block plan (1 запрос)
    resp = await engine.start(QUERY)
    if resp.get("type") != "plan":
        return False, f"Round {i}: got {resp.get('type')} mode={resp.get('mode')} questions={resp.get('questions')}"

    block_hint, patch = llm_result_to_decision(resp)

    # 2) pick game
    slots = {"_situation": QUERY}
    slots.update(patch or {})
    candidates = select_games(QUERY, slots, top_k=10, block_hint=block_hint)
    if not candidates:
        return False, f"Round {i}: no games for block_hint={block_hint}"
    game = candidates[0]

    # 3) AI hook (2-й запрос) — фиксируем модель, чтобы не прыгало
    hook = await generate_ai_hook(
        game=game,
        situation=QUERY,
        slots=slots,
        models=[AI_MODEL],
        max_attempts=1,
    )

    if not hook:
        return False, f"Round {i}: block={block_hint}, game={game.get('title')} AI=FAILED"
    return True, f"Round {i}: block={block_hint}, game={game.get('title')} AI=OK"

async def main():
    if not FORCE_KEY:
        print("ERROR: set OLLAMA_API_KEY_FORCE in .env to measure one-key usage.")
        return

    print("FORCE_FP:", FORCE_FP)
    print("AI_MODEL:", AI_MODEL)

    st0 = load_usage()
    ev0_all = st0.get("events") or []
    ev0 = filter_fp(ev0_all, FORCE_FP)
    n0 = len(ev0)
    pt0, ct0, tt0 = sum_tokens(ev0)

    print("\n=== BASELINE (only FORCE_FP) ===")
    print("events:", n0, "prompt:", pt0, "completion:", ct0, "total:", tt0)

    engine = CampGameEngine()

    for i in range(1, ROUNDS+1):
        ok, msg = await one_round(i, engine)
        print(msg)

        st = load_usage()
        ev = filter_fp(st.get("events") or [], FORCE_FP)
        # покажем последние 2 события forced fp
        last2 = ev[-2:]
        for e in last2:
            print(f"  fp={e.get('fp')} model={e.get('model')} status={e.get('status')} tokens={tok(e)} mode={e.get('mode')}")

        if not ok:
            print("STOP: failure occurred (likely timeout/rate limit).")
            break

        await asyncio.sleep(SLEEP_BETWEEN)

    st1 = load_usage()
    ev1 = filter_fp(st1.get("events") or [], FORCE_FP)
    n1 = len(ev1)
    pt1, ct1, tt1 = sum_tokens(ev1)

    print("\n=== AFTER (only FORCE_FP) ===")
    print("events:", n1, "prompt:", pt1, "completion:", ct1, "total:", tt1)
    print("delta events:", n1 - n0)
    print("delta total tokens:", tt1 - tt0, "(prompt:", pt1-pt0, "completion:", ct1-ct0, ")")

    print("\nlast 6 events (FORCE_FP):")
    for e in ev1[-6:]:
        print(e)

asyncio.run(main())
