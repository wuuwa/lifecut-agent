import json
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


BASE_DIR = Path(__file__).parent
DATASET_DIR = BASE_DIR / "app" / "evals" / "datasets"


def main() -> int:
    intent_cases = load_jsonl(
        DATASET_DIR / "intent_cases.jsonl",
        IntentBenchmarkCase,
    )
    memory_cases = load_jsonl(
        DATASET_DIR / "memory_cases.jsonl",
        MemoryBenchmarkCase,
    )
    report = {
        "intent": run_intent_benchmark(
            IntentClassifier(),
            intent_cases,
        ),
        "memory": run_memory_benchmark(
            MemoryManager(),
            memory_cases,
        ),
    }
    report["all_passed"] = all(
        suite["passed"] == suite["total"]
        for suite in report.values()
        if isinstance(suite, dict) and "passed" in suite
    )

    output_dir = BASE_DIR / "runs" / "benchmarks"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "lifecut_benchmark.json"
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nBenchmark report: {output_path}")
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
