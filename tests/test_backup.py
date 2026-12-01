"""The database backup: a copy that can be trusted, restored, and pruned."""
import gzip
import importlib.util
import sqlite3
from pathlib import Path

import pytest

from mergeseason import store

from test_outcomes_and_collect import PretendGitHub, run_collection

spec = importlib.util.spec_from_file_location("backup", Path(__file__).parent.parent / "tools" / "backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


def test_a_backup_made_while_the_database_is_open_restores_to_the_same_data(tmp_path):
    db, repo, _ = run_collection(tmp_path, PretendGitHub())            # still open, as a running collector's would be
    packed = backup.make(tmp_path / "test.db", tmp_path / "backups", day="20261201")
    assert packed.name == "mergeseason-20261201.db.gz"
    assert not (tmp_path / "backups" / "mergeseason-20261201.db").exists()   # only the compressed file is left
    target = tmp_path / "restored" / "mergeseason.db"
    backup.restore(packed, target)
    restored = store.connect(target)
    for table in ("prs", "repos", "raw_pages", "maintainers", "runs"):
        assert restored.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    assert restored.execute("SELECT outcome30 FROM prs WHERE number = 3").fetchone()[0] == "open_reply"


def test_restoring_never_silently_replaces_an_existing_database(tmp_path):
    run_collection(tmp_path, PretendGitHub())
    packed = backup.make(tmp_path / "test.db", tmp_path / "backups", day="20261201")
    target = tmp_path / "live.db"
    target.write_bytes(b"the current database")
    backup.restore(packed, target)
    assert (tmp_path / "live.db.before-restore").read_bytes() == b"the current database"
    assert sqlite3.connect(target).execute("SELECT COUNT(*) FROM prs").fetchone()[0] == 5
    with pytest.raises(SystemExit):                                      # a second restore will not overwrite the kept copy
        backup.restore(packed, target)


def test_a_damaged_backup_is_refused(tmp_path):
    bad = tmp_path / "mergeseason-20261201.db.gz"
    with gzip.open(bad, "wb") as f:
        f.write(b"this is not a database")
    with pytest.raises((SystemExit, sqlite3.DatabaseError)):
        backup.restore(bad, tmp_path / "out.db")


def test_only_the_seven_newest_dated_backups_are_kept():
    names = [f"mergeseason-202612{d:02d}.db.gz" for d in range(1, 11)] + ["pseudonym.key", "notes.txt"]
    assert backup.stale(names) == ["mergeseason-20261201.db.gz", "mergeseason-20261202.db.gz", "mergeseason-20261203.db.gz"]
    assert backup.stale(names[:5]) == []                                  # fewer than seven: nothing to remove
    assert "pseudonym.key" not in backup.stale(names)                     # the key is never pruned
