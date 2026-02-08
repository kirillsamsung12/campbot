import os, json, asyncio, time
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(".env", override=True)

from llm_block_engine import CampGameEngine, llm_result_to_decision
from selection import select_games
from ollama_ai_hooks import generate_ai_hook

USAGE = Path("ollama_usage_state.json")

ROUNDS = 10

# максимально "несомневающийся" запрос, чтобы LLM не задавал уточнений
QUERY = (
    "2 день смены (оргпериод), 10 лет, на улице, после обеда, "
    "цель: командообразование, тактилка была утром, без ожидания столовой."
)

def load_usage():
    if not USAGE.exists():
        return {"events": []}
    return json.loads(USAGE.read_text(encoding="utf-8"))

def tok(e):
    return int(e.get("prompt_tokens", 0)) + int(e.get("completion_tokens", 0))

def last_events(st, n=6):
    ev = st.get("events") or []
    return ev[-n:]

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

    # 3) AI hook (2-й запрос)
    hook = await generate_ai_hook(
        game=game,
        situation=QUERY,
        slots=slots,
        models=None,
        max_attempts=1,
    )

    if not hook:
        return True, f"Round {i}: block={block_hint}, game={game.get('title')} AI=FAILED"
    return True, f"Round {i}: block={block_hint}, game={game.get('title')} AI=OK"

async def main():
    force = (os.environ.get("OLLAMA_API_KEY_FORCE") or "").strip()
    if not force:
        print("ERROR: OLLAMA_API_KEY_FORCE is not set. Add it to .env for one-key testing.")
        return

    # снимем baseline
    st0 = load_usage()
    n0 = len(st0.get("events") or [])
    pt0, ct0, tt0 = sum_tokens(st0.get("events") or [])
    print("=== BASELINE ===")
    print("events:", n0, "prompt_tokens:", pt0, "completion_tokens:", ct0, "total:", tt0)
    if n0:
        fps0 = sorted(set((e.get("fp") for e in last_events(st0, 30))))
        print("last fps:", fps0)

    engine = CampGameEngine()

    for i in range(1, ROUNDS+1):
        ok, msg = await one_round(i, engine)
        print(msg)

        st = load_usage()
        ev = last_events(st, 2)  # обычно как раз 2 события на круг
        if ev:
            print("  last2:")
            for e in ev:
                print(f"    ts={e.get('ts'):.0f} fp={e.get('fp')} model={e.get('model')} status={e.get('status')} tokens={tok(e)} mode={e.get('mode')}")
        else:
            print("  (no usage events yet)")

        if not ok:
            break

    # итог
    st1 = load_usage()
    n1 = len(st1.get("events") or [])
    pt1, ct1, tt1 = sum_tokens(st1.get("events") or [])
    print("\n=== AFTER ===")
    print("events:", n1, "prompt_tokens:", pt1, "completion_tokens:", ct1, "total:", tt1)
    print("delta events:", n1 - n0)
    print("delta tokens total:", tt1 - tt0, "(prompt:", pt1-pt0, "completion:", ct1-ct0, ")")

    fps = sorted(set((e.get("fp") for e in last_events(st1, 50))))
    print("last fps (should be ONE):", fps)

    # покажем последние 10 событий
    print("\nlast 10 events:")
    for e in last_events(st1, 10):
        print(e)

asyncio.run(main())
