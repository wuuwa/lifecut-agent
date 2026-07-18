from typing import Any, Protocol

class MemoryRepository(Protocol):
    def load_memory(self, user_id: str) -> dict[str, Any]:
        ...

    def save_memory(
        self,
        user_id: str,
        memory: dict[str, Any],
    ) -> None:
        ...

    def delete_memory(self, user_id: str) -> None:
        ...