"""Make a dated, compressed copy of the working database for the private backup repository.

  python tools/backup.py make             -> data/backups/mergeseason-YYYYMMDD.db.gz, and prints its path
  python tools/backup.py restore FILE     -> unpacks FILE to data/mergeseason.db (refuses to overwrite a newer one)
  python tools/backup.py stale NAME ...   -> prints which of the given backup names are older than the seven newest

The copy is taken through SQLite's own backup interface, so it is consistent even
while a collector is writing, and it is checked before it is compressed. The file
contains usernames (in the stored GitHub pages): it belongs in the private
repository only.
"""
from __future__ import annotations

import gzip
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
KEEP = 7
_NAME = re.compile(r"^mergeseason-(\d{8})\.db\.gz$")


def make(source: Path, folder: Path, day: str | None = None) -> Path:
    """Copy `source` safely, check the copy, and compress it. Returns the compressed file."""
    day = day or datetime.now(timezone.utc).strftime("%Y%m%d")
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder / f"mergeseason-{day}.db"
    packed = folder / f"mergeseason-{day}.db.gz"
    live = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    copy = sqlite3.connect(plain)
    try:
        live.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("the copy failed its integrity check; nothing was written")
        copy.execute("PRAGMA journal_mode = DELETE")      # one self-contained file, with no side files to forget
    finally:
        copy.close()
        live.close()
    with plain.open("rb") as raw, gzip.open(packed, "wb", compresslevel=6) as out:
        shutil.copyfileobj(raw, out, 1 << 20)
    plain.unlink()
    return packed


def restore(packed: Path, target: Path) -> None:
    """Unpack a backup to `target`. An existing database is kept beside it, never silently replaced."""
    if target.exists():
        kept = target.with_name(target.name + ".before-restore")
        if kept.exists():
            raise SystemExit(f"{kept} already exists; move it away first")
        target.rename(kept)
    target.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(packed, "rb") as raw, target.open("wb") as out:
        shutil.copyfileobj(raw, out, 1 << 20)
    check = sqlite3.connect(target)
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("the restored database failed its integrity check")
    finally:
        check.close()


def stale(names: list[str], keep: int = KEEP) -> list[str]:
    """Of these file names, the dated backups beyond the `keep` newest. Anything not a dated backup is left alone."""
    dated = sorted((n for n in names if _NAME.match(n)), reverse=True)
    return sorted(dated[keep:])


def main(argv: list[str]) -> None:
    if argv[:1] == ["make"]:
        print(make(DATA / "mergeseason.db", DATA / "backups"))
    elif argv[:1] == ["restore"] and len(argv) == 2:
        restore(Path(argv[1]), DATA / "mergeseason.db")
        print(DATA / "mergeseason.db")
    elif argv[:1] == ["stale"]:
        print("\n".join(stale(argv[1:])))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
