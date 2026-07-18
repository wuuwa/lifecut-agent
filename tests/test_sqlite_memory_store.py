import pytest

from app.harness.sqlite_memory_store import SQLiteMemoryStore

def test_sqlite_memory_store_replace_and_rejects_invalid_user_id(tmp_path):
    store = SQLiteMemoryStore(
        db_path=str(tmp_path / "lifecut.db"),
    )

    store.save_memory("TEST_USER", {"version": 1})
    store.save_memory("TEST_USER", {"version": 2})

    assert store.load_memory("TEST_USER") == {"version": 2}

    with pytest.raises(ValueError):
        store.save_memory("../outside", {"foo": "bar"})