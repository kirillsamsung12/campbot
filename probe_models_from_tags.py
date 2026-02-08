import os, json, asyncio, httpx
from dotenv import load_dotenv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

HOST = (os.environ.get("OLLAMA_HOST") or "https://api.ollama.com").rstrip("/")
RAW_KEYS = (os.environ.get("OLLAMA_API_KEYS") or "").strip()
KEY = (RAW_KEYS.split(",")[0].strip() if RAW_KEYS else "")

# Настройки (можно менять через env)
TIMEOUT = float(os.environ.get("PROBE_TIMEOUT", "12"))     # таймаут на один запрос
RETRIES = int(os.environ.get("PROBE_RETRIES", "1"))        # повторов при таймауте
MAX_MODELS = int(os.environ.get("PROBE_MAX_MODELS", "9999"))  # ограничить количество (если нужно)

headers = {"Authorization": f"Bearer {KEY}"} if KEY else {}

def _err_text(resp):
    try:
        j = resp.json()
        return (j.get("error") or "").strip()
    except Exception:
        return (resp.text or "")[:200]

async def main():
    if not KEY:
        print("❌ OLLAMA_API_KEYS is empty in .env")
        return

    async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers) as c:
        # 1) взять модели из /api/tags
        tags = await c.get(HOST + "/api/tags")
        if tags.status_code >= 400:
            print("❌ /api/tags failed:", tags.status_code, tags.text[:200])
            return
        data = tags.json()
        models = [m["name"] for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
        models = sorted(set(models))[:MAX_MODELS]

        print("HOST:", HOST)
        print("MODELS FROM TAGS:", len(models))
        print("TIMEOUT:", TIMEOUT, "RETRIES:", RETRIES, "MAX_MODELS:", MAX_MODELS)
        print()

        results = {
            "ok": [],
            "premium": [],
            "model_unavailable": [],
            "timeout": [],
            "empty": [],
            "other_error": [],
        }

        # минимальный быстрый запрос (чтобы ускорить и не генерить простыни)
        # num_predict сильно ускоряет ответ на больших моделях
        def payload_for(model):
            return {
                "model": model,
                "messages": [{"role": "user", "content": "Ответь одним словом: OK"}],
                "stream": False,
                "options": {
                    "temperature": 0,
                    "num_predict": 8,
                },
            }

        for idx, model in enumerate(models, 1):
            status = None
            err = ""
            content = ""

            for attempt in range(RETRIES + 1):
                try:
                    rr = await c.post(HOST + "/api/chat", json=payload_for(model))
                    status = rr.status_code

                    if status < 400:
                        j = rr.json()
                        content = ((j.get("message") or {}).get("content") or "").strip()
                        break

                    err = _err_text(rr).lower()

                    # premium / подписка
                    if status == 403 and "subscription" in err or "premium" in err:
                        break

                    # model not found/unavailable
                    if status in (400, 404) and any(x in err for x in ["model", "not found", "does not exist", "unavailable"]):
                        break

                    # иначе выходим (другие ошибки не ретраим)
                    break

                except httpx.ReadTimeout:
                    status = "timeout"
                    err = "timeout"
                    if attempt < RETRIES:
                        continue
                    break
                except Exception as e:
                    status = "error"
                    err = str(e)
                    break

            # классификация результата
            if status == "timeout":
                results["timeout"].append(model)
                print(f"{idx:>3}/{len(models)} ⏳ {model} -> TIMEOUT")
                continue

            if status == "error":
                results["other_error"].append((model, err))
                print(f"{idx:>3}/{len(models)} ❌ {model} -> EXC {err[:80]!r}")
                continue

            if isinstance(status, int) and status < 400:
                if content:
                    results["ok"].append(model)
                    print(f"{idx:>3}/{len(models)} ✅ {model} -> {content!r}")
                else:
                    results["empty"].append(model)
                    print(f"{idx:>3}/{len(models)} ⚠️  {model} -> EMPTY")
                continue

            if status == 403 and ("subscription" in err or "premium" in err):
                results["premium"].append(model)
                print(f"{idx:>3}/{len(models)} 💎 {model} -> PREMIUM (403)")
                continue

            if status in (400, 404) and any(x in err for x in ["model", "not found", "does not exist", "unavailable"]):
                results["model_unavailable"].append(model)
                print(f"{idx:>3}/{len(models)} 🚫 {model} -> MODEL_UNAVAILABLE ({status})")
                continue

            # остальные ошибки
            results["other_error"].append((model, f"{status} {err}"))
            print(f"{idx:>3}/{len(models)} ❓ {model} -> {status} {err[:120]!r}")

        # сохранить отчет
        out_path = BASE_DIR / "models_probe_results.json"
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

        print("\n=== SUMMARY ===")
        print("OK:", len(results["ok"]))
        print("EMPTY:", len(results["empty"]))
        print("TIMEOUT:", len(results["timeout"]))
        print("PREMIUM:", len(results["premium"]))
        print("MODEL_UNAVAILABLE:", len(results["model_unavailable"]))
        print("OTHER_ERROR:", len(results["other_error"]))
        print("Saved to:", out_path)

        # “free available” = ok + empty + timeout (timeout может быть просто медленным, но доступным)
        free_like = results["ok"] + results["empty"] + results["timeout"]
        print("\nFREE_LIKE_MODELS=" + ",".join(free_like[:50]) + (" ..." if len(free_like) > 50 else ""))

asyncio.run(main())
