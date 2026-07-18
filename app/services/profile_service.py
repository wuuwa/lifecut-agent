from app.core.ports import UserProfileRepository
from app.core.schemas import UserProfile

class ProfileService:
    def __init__(
        self,
        repository: UserProfileRepository,
    ):
        self.repository = repository

    def save(
        self,
        profile: UserProfile,
    ) -> UserProfile:
        self.repository.save_profile(profile)
        return profile

    def get(
        self,
        user_id: str,
    ) -> UserProfile | None:
        return self.repository.load_profile(user_id)