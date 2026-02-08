import os, json, asyncio, time
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(".env", override=True)

from llm_block_engine import CampGameEngine, llm_result_to_decision
from selection import select_games
from ollama_ai_hooks import generate_ai_hook
from api_status import get_api_status_text

USAGE = Path("ollama_usage_state.json")

QUERY = "2 день смены, 10 лет, на улице, после обеда, нужно подобрать игру"

ROUNDS = 10

def last_events(n=2):
    if not USAGE.exists():
        return []
    st = json.loads(USAGE.read_text(encoding="utf-8"))
    ev = st.get("events") or []
    return ev[-n:]

def tok(e):
    return int(e.get("prompt_tokens", 0)) + int(e.get("completion_tokens", 0))

async def one_round(i: int, engine: CampGameEngine):
    # 1) LLM block decision (1 запрос)
    resp = await engine.start(QUERY)
    if resp.get("type") != "plan":
        return False, f"Round {i}: got questions/error: {resp.get('type')} {resp.get('mode')}"

    block_hint, patch = llm_result_to_decision(resp)

    # 2) selection -> pick one game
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
        # даже если hook None, запрос мог потратиться — считаем круг выполненным
        return True, f"Round {i}: block={block_hint}, game={game.get('title')} AI=FAILED"

    return True, f"Round {i}: block={block_hint}, game={game.get('title')} AI=OK"

async def main():
    print("=== BEFORE ===")
    try:
        print(get_api_status_text())
    except Exception as e:
        print("api_status error:", e)

    engine = CampGameEngine()

    start_events = last_events(5)
    start_count = len(json.loads(USAGE.read_text(encoding="utf-8")).get("events", [])) if USAGE.exists() else 0

    for i in range(1, ROUNDS + 1):
        before = last_events(2)
        ok, msg = await one_round(i, engine)
        after = last_events(2)
        print(msg)

        if after:
            print("  last events:")
            for e in after:
                print(f"    fp={e.get('fp')} model={e.get('model')} status={e.get('status')} tokens={tok(e)} mode={e.get('mode')}")
        else:
            print("  (no usage events yet)")

        if not ok:
            break

    print("\n=== AFTER ===")
    print(get_api_status_text())

    if USAGE.exists():
        st = json.loads(USAGE.read_text(encoding="utf-8"))
        total = len(st.get("events") or [])
        print("\nusage events total:", total, " (+", total - start_count, ")")
        print("last 5 events:")
        for e in (st.get("events") or [])[-5:]:
            print(e)

asyncio.run(main())
