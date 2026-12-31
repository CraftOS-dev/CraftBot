"""CraftBot's own files stay in bounds: logs, recorded LLM calls, file search
indexes and database space."""

import os
import sqlite3
import time
from datetime import datetime, timedelta

import pytest

from app import housekeeping, logger as app_logger
from app.usage.llm_call_storage import LLMCallRow, LLMCallStorage
from app.utils import file_index

DAY = 86400


def _call(session_id=None, task_id=None, days_ago=0, prompt="p"):
    return LLMCallRow(
        provider="p",
        model="m",
        system_prompt="",
        user_prompt=prompt,
        response="",
        status="success",
        session_id=session_id,
        task_id=task_id,
        timestamp=datetime.now() - timedelta(days=days_ago),
    )


# ── Logs ────────────────────────────────────────────────────────────────


def _run(root, name, days_ago, size=10, session="main"):
    log = root / name / session / "session.log"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"x" * size)
    stamp = time.time() - days_ago * DAY
    os.utime(log, (stamp, stamp))
    return root / name


def test_old_run_logs_go_and_other_folders_stay(tmp_path, monkeypatch):
    current = _run(tmp_path, "20260101000000", 40)
    monkeypatch.setattr(app_logger, "_run_log_dir", current)
    old = _run(tmp_path, "20260102000000", 20)
    named = _run(tmp_path, "terminal_20260103000000", 20)
    recent = _run(tmp_path, "20260104000000", 3)
    foreign = _run(tmp_path, "prompt_compare", 90)
    assert app_logger.prune_run_logs(tmp_path, 14, 10**9) == 20
    assert not old.exists() and not named.exists()
    assert current.exists() and recent.exists() and foreign.exists()


def test_a_run_still_being_written_is_not_old(tmp_path, monkeypatch):
    monkeypatch.setattr(app_logger, "_run_log_dir", None)
    run = _run(tmp_path, "20260101000000", 60)
    (run / "all.log").write_text("still running")
    assert app_logger.prune_run_logs(tmp_path, 14, 10**9) == 0
    assert run.exists()


def test_the_oldest_logs_go_first_when_all_are_too_large(tmp_path, monkeypatch):
    current = _run(tmp_path, "20260109000000", 0, size=50)
    monkeypatch.setattr(app_logger, "_run_log_dir", current)
    a, b, c = (
        _run(tmp_path, f"2026010{n}000000", 10 - n, size=40) for n in (1, 2, 3)
    )
    app_logger.prune_run_logs(tmp_path, 14, 100)
    assert not a.exists() and not b.exists()
    assert c.exists() and current.exists()


# ── A deleted chat ──────────────────────────────────────────────────────


@pytest.fixture
def calls(tmp_path, monkeypatch):
    from app.usage import llm_call_storage

    store = LLMCallStorage(str(tmp_path / "llm_calls.db"))
    monkeypatch.setattr(llm_call_storage, "_llm_call_storage", store)
    return store


def test_a_deleted_chat_takes_its_prompts_and_logs_along(
    tmp_path, monkeypatch, calls
):
    monkeypatch.setattr(app_logger, "logs_root", lambda: tmp_path / "logs")
    first = _run(tmp_path / "logs", "20260101000000", 1, session="chat1")
    second = _run(tmp_path / "logs", "20260102000000", 1, session="chat1")
    other = _run(tmp_path / "logs", "20260103000000", 1, session="chat2")
    calls.insert(_call("chat1", "chat1"))
    calls.insert(_call("chat1", "sub_1"))  # its sub-agent
    calls.insert(_call(None, "chat1"))
    calls.insert(_call("chat2", "chat2"))
    calls.insert(_call(None, None))

    housekeeping.forget_chat("chat1")
    housekeeping._deletions.submit(lambda: None).result(timeout=30)

    assert [r["session_id"] for r in calls.recent()] == [None, "chat2"]
    assert not (first / "chat1").exists() and not (second / "chat1").exists()
    assert (other / "chat2").exists()
    # A call still in flight when the chat was deleted is not recorded.
    assert calls.insert(_call("chat1", "chat1")) == 0
    assert calls.count() == 2


def test_a_large_chat_is_deleted_completely(calls):
    with sqlite3.connect(calls._db_path) as conn:
        conn.executemany(
            "INSERT INTO llm_calls(timestamp, provider, model, session_id)"
            " VALUES ('2026', 'p', 'm', ?)",
            [("chat1",)] * 450 + [("chat2",)],
        )
    assert calls.delete_session("chat1") == 450
    assert calls.count() == 1


def test_main_logs_are_never_deleted_as_a_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(app_logger, "logs_root", lambda: tmp_path)
    run = _run(tmp_path, "20260101000000", 1)
    app_logger.delete_session_logs("main")
    assert (run / "main").exists()


def test_old_calls_of_sessions_that_are_gone_are_deleted(monkeypatch, calls):
    from types import SimpleNamespace

    from app.usage import session_storage

    live = [{"session_id": "main"}, {"session_id": "chat2"}]
    monkeypatch.setattr(
        session_storage,
        "get_session_storage",
        lambda: SimpleNamespace(get_all_sessions=lambda: live),
    )
    for row in (
        _call("gone", days_ago=20, prompt="old, gone"),
        _call("gone", days_ago=2, prompt="recent, gone"),
        _call("chat2", days_ago=20, prompt="old, live"),
        _call(None, "chat2", days_ago=20, prompt="old, live by task"),
        _call("main", days_ago=20, prompt="main"),
        _call(None, None, days_ago=20, prompt="no session"),
    ):
        calls.insert(row)
    assert housekeeping.prune_orphan_llm_calls() == 1
    assert "old, gone" not in {r["user_prompt"] for r in calls.recent()}
    assert calls.count() == 5
    # A session list without main cannot be right: nothing is deleted.
    live.clear()
    assert housekeeping.prune_orphan_llm_calls() == 0
    assert calls.count() == 5


def test_the_oldest_calls_go_first_when_all_are_too_large(calls):
    for i in range(500):
        calls.insert(_call("main", prompt=f"{i} " + "x" * 10_000))
    limit = 2_500_000
    assert calls.delete_over_size(limit) == 400  # two batches
    left = [r["user_prompt"].split()[0] for r in calls.recent(500)]
    assert left == [str(i) for i in range(499, 399, -1)]
    assert calls.delete_over_size(limit) == 0


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_recorded_calls_are_readable_by_the_owner_only(tmp_path):
    path = tmp_path / "llm_calls.db"
    LLMCallStorage(str(path)).insert(_call("main"))
    path.chmod(0o644)  # as earlier versions left it
    store = LLMCallStorage(str(path))
    assert path.stat().st_mode & 0o777 == 0o600
    store.insert(_call("main"))
    assert store.count() == 2


def test_calls_are_kept_14_days_unless_the_user_chose_otherwise(tmp_path):
    from app.security.policy import SecurityLevel, SecurityStore, preset

    assert {preset(level).retention_days for level in SecurityLevel} == {14}
    store = SecurityStore(tmp_path / "security.json")
    assert store.policy.retention_days == 14
    store.update({"retention_days": 0})
    assert SecurityStore(store.path).policy.retention_days == 0


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps open files")
def test_a_session_logs_on_after_its_log_was_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(app_logger, "_run_log_dir", tmp_path)
    log = tmp_path / "idle" / "session.log"
    app_logger.ensure_session_log_sink("idle")
    try:
        log.unlink()
        with app_logger.logger.contextualize(session="idle"):
            app_logger.logger.error("back again")
        app_logger.logger.complete()
        assert "back again" in log.read_text()
    finally:
        app_logger.remove_session_log_sink("idle")


# ── Database space ──────────────────────────────────────────────────────


def _bloated(path, wal):
    with sqlite3.connect(path) as conn:
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, body BLOB)")
        conn.executemany(
            "INSERT INTO t(body) VALUES (?)", ((os.urandom(4096),) for _ in range(900))
        )
        conn.commit()
        conn.execute("DELETE FROM t WHERE id > 100")
        conn.commit()
    conn.close()


@pytest.mark.parametrize("wal", [False, True])
def test_empty_database_space_goes_back_to_the_disk(tmp_path, monkeypatch, wal):
    monkeypatch.setattr(housekeeping, "DB_MIN_FREE_BYTES", 1024 * 1024)
    path = tmp_path / "a.db"
    _bloated(path, wal)
    before = path.stat().st_size
    freed = housekeeping.compact_database(path, lambda: True)
    assert freed > 2 * 1024 * 1024
    assert path.stat().st_size <= before - freed + 8192
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 100
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    # Nothing left to gain: left alone.
    assert housekeeping.compact_database(path, lambda: True) == 0


def test_compacting_stops_when_a_session_starts_to_work(tmp_path, monkeypatch):
    monkeypatch.setattr(housekeeping, "DB_MIN_FREE_BYTES", 1024 * 1024)
    path = tmp_path / "a.db"
    _bloated(path, False)
    real = sqlite3.connect

    class Eager(sqlite3.Connection):
        def set_progress_handler(self, handler, n):
            super().set_progress_handler(handler, 10 if n else 0)

    monkeypatch.setattr(
        housekeeping.sqlite3, "connect", lambda *a, **k: real(*a, factory=Eager, **k)
    )
    before = path.stat().st_size
    assert housekeeping.compact_database(path, lambda: False) == 0
    assert path.stat().st_size == before
    with real(path) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_a_full_disk_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(housekeeping, "DB_MIN_FREE_BYTES", 1024 * 1024)
    path = tmp_path / "a.db"
    _bloated(path, False)
    from types import SimpleNamespace

    monkeypatch.setattr(
        housekeeping.shutil, "disk_usage", lambda _p: SimpleNamespace(free=1024)
    )
    assert housekeeping.compact_database(path, lambda: True) == 0


# ── File search indexes ─────────────────────────────────────────────────


@pytest.fixture
def indexes(tmp_path, monkeypatch):
    storage = tmp_path / "indexes"
    monkeypatch.setattr(file_index, "_INDEX_STORAGE_ROOT", str(storage))
    monkeypatch.setattr(file_index, "_watchers", {})
    yield storage
    for watcher in file_index._watchers.values():
        watcher.stop()


def _folder(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    (folder / "report.txt").write_text("x")
    return folder


def _age(root, days):
    stamp = str(time.time() - days * DAY)
    conn = file_index._connect(str(root))
    with conn:
        conn.execute("UPDATE meta SET value = ? WHERE key != 'indexed_root'", (stamp,))
    conn.close()


def test_unused_indexes_go_and_are_built_again_on_demand(tmp_path, indexes):
    used, unused, gone = (_folder(tmp_path, n) for n in ("used", "unused", "gone"))
    for folder in (used, unused, gone):
        assert file_index.find_files(str(folder), "*.txt", True)["matches"]
    _age(unused, 15)
    for path in gone.iterdir():
        path.unlink()
    file_index._watchers.pop(os.path.normcase(str(gone))).stop()
    gone.rmdir()

    assert file_index.remove_unused(14) > 0
    assert len(list(indexes.iterdir())) == 1
    assert os.path.normcase(str(unused)) not in file_index._watchers
    assert os.path.normcase(str(used)) in file_index._watchers

    # Files that changed while there was no index are found again.
    (unused / "new.txt").write_text("y")
    found = file_index.find_files(str(unused), "*.txt", True)["matches"]
    assert {os.path.basename(p) for p in found} == {"report.txt", "new.txt"}


def test_an_index_in_use_stays_and_is_checked_at_the_next_search(
    tmp_path, indexes, monkeypatch
):
    folder = _folder(tmp_path, "docs")
    file_index.find_files(str(folder), "*.txt", True)
    _age(folder, 15)

    def in_use(*args):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(file_index.os, "replace", in_use)
        assert file_index.remove_unused(14) == 0
    (folder / "new.txt").write_text("y")
    found = file_index.find_files(str(folder), "*.txt", True)["matches"]
    assert {os.path.basename(p) for p in found} == {"report.txt", "new.txt"}


def test_a_leftover_of_an_interrupted_removal_is_cleared(tmp_path, indexes):
    leftover = indexes / "c_1234.removed"
    leftover.mkdir(parents=True)
    (leftover / "findindex.db").write_text("half")
    file_index.remove_unused(14)
    assert not leftover.exists()


def test_a_search_keeps_its_index(tmp_path, indexes):
    folder = _folder(tmp_path, "docs")
    file_index.find_files(str(folder), "*.txt", True)
    _age(folder, 30)
    file_index.find_files(str(folder), "*.txt", True)
    assert file_index.remove_unused(14) == 0
