import os
import asyncio
import httpx
from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)

def pick_base():
    return (os.environ.get("OLLAMA_BASE_URL") or os.environ.get("OLLAMA_API_BASE") or "").strip().rstrip("/")

def pick_key():
    return (os.environ.get("OLLAMA_API_KEY") or os.environ.get("OLLAMA_KEY") or "").strip()

async def main():
    base = pick_base()
    key = pick_key()
    if not base:
        print("No OLLAMA_BASE_URL/OLLAMA_API_BASE in env")
        return

    headers = {"Authorization": f"Bearer {key}"} if key else {}
    async with httpx.AsyncClient(timeout=12.0, headers=headers) as client:
        # сначала получим tags
        r = await client.get(f"{base}/api/tags")
        if r.status_code >= 400:
            print("api/tags failed:", r.status_code, r.text[:200])
            return
        data = r.json()
        models = [m["name"] for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
        models = sorted(set(models))

        ok = []
        for m in models:
            payload = {
                "model": m,
                "messages": [{"role": "user", "content": "Ответь одним словом: OK"}],
                "stream": False,
                "options": {"temperature": 0},
            }
            try:
                rr = await client.post(f"{base}/api/chat", json=payload)
                if rr.status_code < 400:
                    j = rr.json()
                    content = ((j.get("message") or {}).get("content") or "").strip()
                    if content:
                        print(f"✅ {m:25} -> {content[:30]!r}")
                        ok.append(m)
                    else:
                        print(f"⚠️  {m:25} -> empty content")
                else:
                    err = ""
                    try:
                        err = (rr.json().get("error") or "")
                    except Exception:
                        err = rr.text[:120]
                    print(f"❌ {m:25} -> {rr.status_code} {err!r}")
            except Exception as e:
                print(f"❌ {m:25} -> EXC {e}")

        print("\nWORKING_MODELS=", ",".join(ok))

asyncio.run(main())
