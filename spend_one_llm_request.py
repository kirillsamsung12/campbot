import asyncio, json
from pathlib import Path

from llm_block_engine import CampGameEngine
from api_status import get_api_status_text

USAGE = Path("ollama_usage_state.json")

async def main():
    print("=== BEFORE ===")
    try:
        print(get_api_status_text())
    except Exception as e:
        print("api_status error:", e)

    engine = CampGameEngine()

    # это “стандартный” запрос (одна ситуация)
    q = "10 лет, улица, 2 день, после обеда, подобрать игру"
    resp = await engine.start(q)
    print("\nLLM response type:", resp.get("type"), "mode:", resp.get("mode"))

    print("\n=== AFTER ===")
    print(get_api_status_text())

    if USAGE.exists():
        st = json.loads(USAGE.read_text(encoding="utf-8"))
        events = st.get("events") or []
        if events:
            last = events[-1]
            print("\nLast event:", last)
            print("Last total tokens:", int(last.get("prompt_tokens",0)) + int(last.get("completion_tokens",0)))
        else:
            print("\nNo events in usage file yet.")
    else:
        print("\nNo ollama_usage_state.json yet.")

asyncio.run(main())
