import copy
from typing import Any

from app.core.errors import PolicyViolationError
from app.core.schemas import StatePatch


class MergePolicy:
    REJECT = "reject"
    MERGE = "merge"
    SUPERVISOR = "supervisor"


class StatePatchBuilder:
    def build(
        self,
        before: dict[str, Any],
        after: dict[str, Any],
    ) -> StatePatch:
        set_ops: dict[str, Any] = {}
        append_ops: dict[str, list[Any]] = {}
        delete_ops: list[str] = []

        for key in before:
            if key not in after:
                delete_ops.append(key)

        for key, after_value in after.items():
            if key not in before:
                set_ops[key] = copy.deepcopy(after_value)
                continue

            before_value = before[key]
            if after_value == before_value:
                continue

            if isinstance(before_value, list) and isinstance(after_value, list):
                if after_value[: len(before_value)] == before_value:
                    appended = after_value[len(before_value):]
                    if appended:
                        append_ops[key] = copy.deepcopy(appended)
                else:
                    set_ops[key] = copy.deepcopy(after_value)
            else:
                set_ops[key] = copy.deepcopy(after_value)

        return StatePatch(
            set=set_ops,
            append=append_ops,
            delete=delete_ops,
            expected_version=int(before.get("_state_version", 0)),
        )


class StatePatchApplier:
    def __init__(
        self,
        merge_policy: str = MergePolicy.REJECT,
    ):
        self.merge_policy = merge_policy

    def apply(
        self,
        memory: dict[str, Any],
        patch: StatePatch,
    ) -> None:
        current_version = int(memory.get("_state_version", 0))

        if patch.expected_version != current_version:
            if self.merge_policy == MergePolicy.REJECT:
                raise PolicyViolationError(
                    f"StatePatch版本冲突：expected={patch.expected_version}, current={current_version}"
                )

            if self.merge_policy == MergePolicy.SUPERVISOR:
                raise PolicyViolationError(
                    "StatePatch版本冲突，需要 Supervisor 决策"
                )

        for key in patch.delete:
            memory.pop(key, None)

        for key, value in patch.set.items():
            if (
                key in memory
                and memory[key] != value
                and patch.expected_version != current_version
                and self.merge_policy == MergePolicy.REJECT
            ):
                raise PolicyViolationError(f"StatePatch set 冲突：{key}")

            memory[key] = copy.deepcopy(value)

        for key, values in patch.append.items():
            existing = memory.setdefault(key, [])
            if not isinstance(existing, list):
                if self.merge_policy == MergePolicy.MERGE:
                    memory[key] = copy.deepcopy(values)
                    continue

                raise PolicyViolationError(f"StatePatch append 目标不是列表：{key}")

            existing.extend(copy.deepcopy(values))

        memory["_state_version"] = current_version + 1
