import pytest

from app.harness.memory_store import MemoryStore

def test_rejects_unsafe_user_id(tmp_path):
    store = MemoryStore(base_dir=str(tmp_path))

    with pytest.raises(ValueError):
        store.save_memory("../outside", {"foo": "bar"})

def test_atomic_replace_keeps_latest_data(tmp_path):
    store = MemoryStore(base_dir=str(tmp_path))

    store.save_memory("TEST_USER", {"version": 1})
    store.save_memory("TEST_USER", {"version": 2})

    assert store.load_memory("TEST_USER") == {"version": 2}
    assert list(tmp_path.glob("*.tmp")) == []