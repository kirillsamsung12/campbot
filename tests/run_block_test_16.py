import sys
from pathlib import Path

# добавляем корень проекта (…/campbot) в sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
from block_hint import detect_block_hint, get_block_label


def main():
    path = Path("tests/block_cases_16.jsonl")
    lines = path.read_text(encoding="utf-8").splitlines()

    print("=== BOT BLOCK ANSWERS (16 cases) ===")
    for raw in lines:
        case = json.loads(raw)
        text = case["text"]

        # твоя функция умеет принимать slots (необязательно)
        block_key = detect_block_hint(text, {"_situation": text})
        label = get_block_label(block_key)

        print(f'{case["id"]:>2}. BOT -> {block_key} | {label}')
        print(f"    Q: {text}")

if __name__ == "__main__":
    main()
