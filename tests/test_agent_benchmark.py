from pathlib import Path

from app.evals.benchmark import (
    IntentBenchmarkCase,
    MemoryBenchmarkCase,
    load_jsonl,
    run_intent_benchmark,
    run_memory_benchmark,
)
from app.harness.memory_manager import MemoryManager
from app.services.intent_classifier import IntentClassifier


DATASET_DIR = (
    Path(__file__).parents[1]
    / "app"
    / "evals"
    / "datasets"
)


def test_fixed_intent_benchmark_passes():
    cases = load_jsonl(
        DATASET_DIR / "intent_cases.jsonl",
        IntentBenchmarkCase,
    )

    report = run_intent_benchmark(
        IntentClassifier(),
        cases,
    )

    assert report["total"] >= 20
    assert report["passed"] == report["total"]
    assert report["exact_match"] == 1.0
    assert report["micro_f1"] == 1.0


def test_fixed_memory_benchmark_passes():
    cases = load_jsonl(
        DATASET_DIR / "memory_cases.jsonl",
        MemoryBenchmarkCase,
    )

    report = run_memory_benchmark(
        MemoryManager(),
        cases,
    )

    assert report["total"] >= 5
    assert report["passed"] == report["total"]
