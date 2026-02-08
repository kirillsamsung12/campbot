#!/usr/bin/env python3
"""
Оценка accuracy детектора блоков.
Запуск: python tests/eval_block.py
"""

import json
import sys
from pathlib import Path
from collections import defaultdict

# Добавляем родительскую директорию в путь
sys.path.insert(0, str(Path(__file__).parent.parent))

from block_hint import detect_block_hint

CASES_PATH = Path(__file__).parent / "block_cases.jsonl"


def load_cases() -> list[dict]:
    """Загружает тестовые кейсы."""
    if not CASES_PATH.exists():
        print(f"❌ File not found: {CASES_PATH}")
        return []
    
    cases = []
    with open(CASES_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                cases.append(json.loads(line))
    return cases


def evaluate():
    """Запускает оценку и выводит результаты."""
    cases = load_cases()
    if not cases:
        return
    
    correct = 0
    total = len(cases)
    
    # Матрица ошибок
    confusions = defaultdict(lambda: defaultdict(int))
    errors = []
    
    for case in cases:
        query = case["query"]
        expected = case["expected_block"]
        
        predicted = detect_block_hint(query, {})
        
        if predicted == expected:
            correct += 1
        else:
            errors.append({
                "query": query,
                "expected": expected,
                "predicted": predicted,
            })
            confusions[expected][predicted or "None"] += 1
    
    accuracy = correct / total * 100
    
    print(f"\n{'='*60}")
    print(f"BLOCK HINT EVALUATION")
    print(f"{'='*60}")
    print(f"Total cases: {total}")
    print(f"Correct:     {correct}")
    print(f"Accuracy:    {accuracy:.1f}%")
    print(f"{'='*60}")
    
    if errors:
        print(f"\n❌ ERRORS ({len(errors)}):\n")
        for err in errors[:20]:  # Показываем первые 20
            print(f"  Query:    {err['query'][:60]}...")
            print(f"  Expected: {err['expected']}")
            print(f"  Got:      {err['predicted']}")
            print()
        
        print(f"\n📊 CONFUSION MATRIX:")
        print(f"{'Expected':<20} {'Predicted':<20} {'Count':<10}")
        print("-" * 50)
        for expected, preds in sorted(confusions.items()):
            for predicted, count in sorted(preds.items(), key=lambda x: -x[1]):
                print(f"{expected:<20} {predicted:<20} {count:<10}")
    
    print(f"\n{'='*60}")
    
    # Рекомендации
    if accuracy < 80:
        print("\n💡 RECOMMENDATIONS:")
        print("  1. Добавь больше ключевых слов в block_hint.py")
        print("  2. Проверь порядок условий (более специфичные — раньше)")
        print("  3. Добавь обработку контекста (день смены, уже тактились)")
    
    return accuracy


if __name__ == "__main__":
    evaluate()