"""On-disk formats: JSON snapshot with atomic replace, JSON-lines write-ahead log."""

import contextlib
import json
import os
import tempfile
from pathlib import Path

from local_db.errors import CorruptWALError, LocalDBError

SNAPSHOT_VERSION = 1

# Raw in-memory shape: {collection_name: {key: record_dict}}
RawStores = dict[str, dict[str | int, dict]]


def read_snapshot(path: Path) -> RawStores:
    """Load the snapshot file into raw per-collection stores. Missing file = empty db."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    doc = json.loads(text)
    if doc.get("version") != SNAPSHOT_VERSION:
        raise LocalDBError(f"unsupported snapshot version {doc.get('version')!r} in {path}")
    return {
        name: {key: record for key, record in pairs} for name, pairs in doc["collections"].items()
    }


def write_snapshot(path: Path, stores: RawStores) -> None:
    """Atomically write the snapshot: temp file + fsync + os.replace."""
    doc = {
        "version": SNAPSHOT_VERSION,
        "collections": {
            name: [[key, record] for key, record in store.items()] for name, store in stores.items()
        },
    }
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp_name)
        raise


class WAL:
    """Append-only JSON-lines log of mutations.

    Each line: {"op": "insert"|"update"|"delete", "c": collection, "k": key, "d": record?}.
    A torn final line (partial write at kill time) is ignored on replay and truncated
    away before the next append; a corrupt non-final line raises CorruptWALError.
    """

    def __init__(self, path: Path, *, fsync: bool = False) -> None:
        self.path = path
        self.fsync = fsync
        self.op_count = 0
        self._file = None
        self._good_end = 0  # byte offset of the end of the last parseable line

    def replay(self) -> list[dict]:
        """Read ops from disk, recording how far the log is intact."""
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            data = b""
        lines = data.split(b"\n")
        # An unterminated tail is a torn write, even if it happens to parse.
        complete, tail = lines[:-1], lines[-1]
        ops = []
        offset = 0
        for i, line in enumerate(complete):
            try:
                op = json.loads(line)
            except json.JSONDecodeError:
                if i == len(complete) - 1 and tail == b"":
                    break  # torn final line: that mutation never happened
                raise CorruptWALError(
                    f"unreadable WAL line {i + 1} in {self.path}; "
                    "later operations may depend on lost state"
                ) from None
            offset += len(line) + 1
            ops.append(op)

        self.op_count = len(ops)
        self._good_end = offset
        return ops

    def append(self, op: dict) -> None:
        if self._file is None:
            self._open_for_append()
        self._file.write(json.dumps(op, separators=(",", ":")) + "\n")
        self._file.flush()
        if self.fsync:
            os.fsync(self._file.fileno())
        self.op_count += 1

    def _open_for_append(self) -> None:
        # Drop any torn tail left by a previous crash before appending after it.
        if self.path.exists() and self.path.stat().st_size > self._good_end:
            os.truncate(self.path, self._good_end)
        self._file = open(self.path, "a", encoding="utf-8")  # noqa: SIM115 — held across appends, closed in close()

    def truncate(self) -> None:
        """Empty the log (called after a successful snapshot)."""
        self.close()
        with open(self.path, "w", encoding="utf-8") as f:
            f.flush()
            os.fsync(f.fileno())
        self.op_count = 0
        self._good_end = 0

    def close(self) -> None:
        if self._file is not None:
            self._file.flush()
            os.fsync(self._file.fileno())
            self._file.close()
            self._file = None
