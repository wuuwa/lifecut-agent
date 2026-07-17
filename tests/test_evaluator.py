import pytest

from app.evals.evaluator import Evaluator, EvalResult

@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([True], True),
        ([True, True], True),
        ([True, False], False),
        ([], False),
    ],
)
def test_all_passed(statuses, expected):
    evaluator = Evaluator()

    for index, status in enumerate(statuses):
        evaluator.results.append(
            EvalResult(
                case_name=f"case_{index}",
                passed=status,
                expected=None,
                actual=None,
                message="test",
            )
        )

    assert evaluator.all_passed() is expected