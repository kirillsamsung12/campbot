import os
import json
import asyncio
import httpx
from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).resolve().parent / ".env", override=True)

def _redact(s: str) -> str:
    if not s:
        return ""
    return s[:4] + "..." + s[-4:]

def _pick_base_url() -> str:
    for k in ["OLLAMA_BASE_URL", "OLLAMA_API_BASE", "OLLAMA_URL", "OLLAMA_ENDPOINT"]:
        v = (os.environ.get(k) or "").strip()
        if v:
            return v.rstrip("/")
    # fallback: попробуем вытащить из OllamaKeyPool, если там хранится
    try:
        from ollama_keypool import OllamaKeyPool
        pool = OllamaKeyPool()
        for attr in ["base_url", "api_base", "url", "endpoint"]:
            v = getattr(pool, attr, None)
            if isinstance(v, str) and v.strip():
                return v.strip().rstrip("/")
    except Exception:
        pass
    return ""

def _pick_key() -> str:
    # наиболее вероятные варианты
    for k in ["OLLAMA_API_KEY", "OLLAMA_KEY", "OLLAMA_TOKEN", "API_KEY"]:
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    # иногда ключи хранят списком
    for k in ["OLLAMA_KEYS", "OLLAMA_API_KEYS"]:
        v = (os.environ.get(k) or "").strip()
        if v:
            return v.split(",")[0].strip()
    return ""

async def main():
    base = _pick_base_url()
    key = _pick_key()

    if not base:
        print("❌ Не нашёл base_url. Добавь в .env OLLAMA_BASE_URL=...")
        return

    headers = {}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    print("BASE:", base)
    print("KEY :", _redact(key) if key else "(no key in env)")

    async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
        # 1) пробуем /api/tags
        for url in [f"{base}/api/tags", f"{base}/v1/models"]:
            try:
                r = await client.get(url)
                ct = r.headers.get("content-type", "")
                print(f"\nGET {url} -> {r.status_code} ({ct})")
                if r.status_code >= 400:
                    try:
                        print("ERR:", r.text[:300])
                    except Exception:
                        pass
                    continue

                data = r.json()
                models = []

                # ollama: {"models":[{"name":"..."}]}
                if isinstance(data, dict) and isinstance(data.get("models"), list):
                    for m in data["models"]:
                        if isinstance(m, dict) and m.get("name"):
                            models.append(m["name"])

                # openai: {"data":[{"id":"..."}]}
                if not models and isinstance(data, dict) and isinstance(data.get("data"), list):
                    for m in data["data"]:
                        if isinstance(m, dict) and m.get("id"):
                            models.append(m["id"])

                models = sorted(set(models))
                print("MODELS:", len(models))
                for m in models:
                    print(" -", m)
            except Exception as e:
                print("EXC:", e)

asyncio.run(main())
