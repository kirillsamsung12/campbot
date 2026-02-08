import os
import json
import httpx
from dotenv import load_dotenv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

host = (os.environ.get("OLLAMA_HOST") or "https://api.ollama.com").rstrip("/")
raw_keys = (os.environ.get("OLLAMA_API_KEYS") or "").strip()
key = (raw_keys.split(",")[0].strip() if raw_keys else "")

def show_models(data):
    models = []
    # ollama-style: {"models":[{"name":"..."}]}
    if isinstance(data, dict) and isinstance(data.get("models"), list):
        for m in data["models"]:
            if isinstance(m, dict) and m.get("name"):
                models.append(m["name"])
    # openai-style: {"data":[{"id":"..."}]}
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        for m in data["data"]:
            if isinstance(m, dict) and m.get("id"):
                models.append(m["id"])
    models = sorted(set(models))
    return models

headers = {}
if key:
    headers["Authorization"] = f"Bearer {key}"

paths = ["/api/tags", "/api/models", "/v1/models"]

print("HOST:", host)
print("KEY :", ("present" if key else "MISSING (set OLLAMA_API_KEYS in .env)"))

with httpx.Client(timeout=20.0, headers=headers) as c:
    for path in paths:
        url = host + path
        try:
            r = c.get(url)
            print(f"\nGET {path} -> {r.status_code}")
            if r.status_code >= 400:
                print((r.text or "")[:300])
                continue
            data = r.json()
            models = show_models(data)
            print("MODELS:", len(models))
            for m in models:
                print(" -", m)
        except Exception as e:
            print("EXC:", e)
