from app.api import create_app
from app.bootstrap import build_container
from app.harness.sqlite_memory_store import SQLiteMemoryStore

memory_store = SQLiteMemoryStore(
    db_path="runs/lifecut.db",
)

container = build_container(
    memory_store=memory_store,
)

app = create_app(container.service)