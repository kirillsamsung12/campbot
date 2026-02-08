import asyncio
from ollama_keypool import OllamaKeyPool

CANDIDATES = [
    # самые частые имена (проверь что есть)
    "llama3:8b",
    "llama3.1:8b",
    "llama3.2:3b",
    "mistral:7b-instruct",
    "qwen2.5:7b",
    "qwen2.5:7b-instruct",
    "qwen2.5:14b",
    "qwen2.5:14b-instruct",
    "gemma2:9b",
]

async def main():
    pool = OllamaKeyPool()
    ok = []
    for m in CANDIDATES:
        payload = {
            "model": m,
            "messages": [{"role": "user", "content": "Ответь одним словом: OK"}],
            "stream": False,
            "options": {"temperature": 0},
        }
        try:
            status, resp = await pool.post_chat(payload, timeout=12.0)
        except Exception as e:
            print(f"{m:22} EXC {e}")
            continue

        err = (resp.get("error") if isinstance(resp, dict) else None) or ""
        content = ""
        if isinstance(resp, dict):
            content = ((resp.get("message") or {}).get("content") or "").strip()

        if status < 400 and content:
            print(f"{m:22} ✅ {status}  content={content[:40]!r}")
            ok.append(m)
        else:
            print(f"{m:22} ❌ {status}  error={err!r}")

    print("\nWORKING_MODELS =", ",".join(ok))

asyncio.run(main())
