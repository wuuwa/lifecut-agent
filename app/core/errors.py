class RuntimeErrorBase(Exception):
    error_type = "RuntimeError"


class TimeoutError(RuntimeErrorBase):
    error_type = "TimeoutError"


class ValidationError(RuntimeErrorBase):
    error_type = "ValidationError"


class ToolExecutionError(RuntimeErrorBase):
    error_type = "ToolExecutionError"


class ModelError(RuntimeErrorBase):
    error_type = "ModelError"


class BudgetExceededError(RuntimeErrorBase):
    error_type = "BudgetExceededError"


class PolicyViolationError(RuntimeErrorBase):
    error_type = "PolicyViolationError"


class CheckpointIdentityMismatch(RuntimeErrorBase):
    error_type = "CheckpointIdentityMismatch"
