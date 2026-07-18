from app.api import create_app
from app.bootstrap import build_container
from app.harness.sqlite_memory_store import SQLiteMemoryStore
from app.harness.sqlite_profile_repository import SQLiteProfileRepository
from app.services.profile_service import ProfileService

db_path = "runs/lifecut.db"

memory_store = SQLiteMemoryStore(
    db_path=db_path,
)

profile_repository = SQLiteProfileRepository(
    db_path=db_path,
)

profile_service = ProfileService(
    repository=profile_repository,
)

container = build_container(
    memory_store=memory_store,
)

app = create_app(
    service=container.service,
    profile_service=profile_service,
)