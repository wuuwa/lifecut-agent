from typing import Any, Protocol
from app.core.schemas import UserProfile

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

class UserProfileRepository(Protocol):
    def save_profile(
        self,
        profile: UserProfile,
    ) -> None:
        ...

    def load_profile(
        self,
        user_id: str,
    ) -> UserProfile | None:
        ...