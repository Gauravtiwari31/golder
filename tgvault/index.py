"""Local SQLite index. Only a CACHE of the Telegram log: lose it -> `tgvault rebuild`."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (
  fid        TEXT PRIMARY KEY,           -- random id, also used in captions + AAD
  path       TEXT NOT NULL,              -- remote path, e.g. /docs/a.pdf
  size       INTEGER NOT NULL,
  mtime      REAL NOT NULL,
  chunk_size INTEGER NOT NULL,
  n_chunks   INTEGER NOT NULL,
  sha256     TEXT,                       -- whole file, set at commit
  status     TEXT NOT NULL CHECK (status IN ('uploading', 'complete')),
  commit_msg INTEGER,                    -- message id of the commit record
  ts         INTEGER NOT NULL            -- upload start, then commit time
);
CREATE INDEX IF NOT EXISTS files_path ON files(path);
CREATE TABLE IF NOT EXISTS chunks (
  fid      TEXT NOT NULL REFERENCES files(fid) ON DELETE CASCADE,
  idx      INTEGER NOT NULL,
  msg_id   INTEGER NOT NULL,             -- Telegram message holding this chunk
  size     INTEGER NOT NULL,             -- plaintext bytes
  enc_size INTEGER NOT NULL,             -- bytes stored on Telegram
  sha256   TEXT,                         -- plaintext hash, for resume checks (NULL after rebuild)
  PRIMARY KEY (fid, idx)
);
"""


class Index:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # --- meta: channel id + vault header ---
    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    # --- writes (each one is its own transaction = durable progress) ---
    def start_file(self, fid: str, path: str, size: int, mtime: float, chunk_size: int, n: int) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO files (fid, path, size, mtime, chunk_size, n_chunks, status, ts)"
                " VALUES (?, ?, ?, ?, ?, ?, 'uploading', ?)",
                (fid, path, size, mtime, chunk_size, n, int(time.time())))

    def add_chunk(self, fid: str, idx: int, msg_id: int, size: int, enc_size: int, sha: str | None) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO chunks (fid, idx, msg_id, size, enc_size, sha256)"
                " VALUES (?, ?, ?, ?, ?, ?)", (fid, idx, msg_id, size, enc_size, sha))

    def complete(self, fid: str, sha: str, commit_msg: int, ts: int) -> None:
        with self.db:
            self.db.execute(
                "UPDATE files SET status = 'complete', sha256 = ?, commit_msg = ?, ts = ? WHERE fid = ?",
                (sha, commit_msg, ts, fid))

    def add_complete(self, meta: dict, chunks: list[tuple], commit_msg: int) -> None:
        """A streamed upload lands in one transaction. chunks: (idx, msg_id, size, enc_size, sha)."""
        with self.db:
            self.db.execute(
                "INSERT INTO files (fid, path, size, mtime, chunk_size, n_chunks, sha256, status,"
                " commit_msg, ts) VALUES (?, ?, ?, ?, ?, ?, ?, 'complete', ?, ?)",
                (meta["fid"], meta["path"], meta["size"], meta["mtime"], meta["chunk_size"], meta["n"],
                 meta["sha256"], commit_msg, meta["ts"]))
            self.db.executemany(
                "INSERT INTO chunks (fid, idx, msg_id, size, enc_size, sha256) VALUES (?, ?, ?, ?, ?, ?)",
                [(meta["fid"], *c) for c in chunks])

    def recommit(self, fid: str, path: str, mtime: float, commit_msg: int) -> None:
        """Rename / touch: same chunks, newer commit record."""
        with self.db:
            self.db.execute("UPDATE files SET path = ?, mtime = ?, commit_msg = ? WHERE fid = ?",
                            (path, mtime, commit_msg, fid))

    def drop_file(self, fid: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM files WHERE fid = ?", (fid,))  # chunks go via CASCADE

    # --- reads ---
    def pending(self, path: str) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM files WHERE path = ? AND status = 'uploading' ORDER BY ts DESC LIMIT 1",
            (path,)).fetchone()

    def pending_fids(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT fid FROM files WHERE status = 'uploading'")}

    def by_path(self, path: str) -> list[sqlite3.Row]:
        """Complete copies of a path, newest commit first (last writer wins)."""
        return self.db.execute(
            "SELECT * FROM files WHERE path = ? AND status = 'complete' ORDER BY commit_msg DESC",
            (path,)).fetchall()

    def by_fid(self, fid: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM files WHERE fid = ? AND status = 'complete'", (fid,)).fetchone()

    def latest(self, path: str) -> sqlite3.Row | None:
        rows = self.by_path(path)
        return rows[0] if rows else None

    def list(self, prefix: str = "/") -> list[sqlite3.Row]:
        # substr instead of LIKE so '%' and '_' in names are not wildcards
        return self.db.execute(
            "SELECT * FROM files WHERE status = 'complete' AND substr(path, 1, ?) = ? ORDER BY path",
            (len(prefix), prefix)).fetchall()

    def chunks(self, fid: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM chunks WHERE fid = ? ORDER BY idx", (fid,)).fetchall()

    # --- rebuild: make the cache match the log ---
    def replace_complete(self, files: list[dict]) -> None:
        """Replace all complete files with what the log says. Pending uploads are kept."""
        with self.db:
            self.db.execute("DELETE FROM files WHERE status = 'complete'")
            for f in files:
                m = f["meta"]
                self.db.execute("DELETE FROM files WHERE fid = ?", (m["fid"],))  # was pending here
                self.db.execute(
                    "INSERT INTO files (fid, path, size, mtime, chunk_size, n_chunks, sha256, status,"
                    " commit_msg, ts) VALUES (?, ?, ?, ?, ?, ?, ?, 'complete', ?, ?)",
                    (m["fid"], m["path"], m["size"], m["mtime"], m["chunk_size"], m["n"],
                     m["sha256"], f["commit"].msg_id, m["ts"]))
                for idx, entry in f["chunks"].items():
                    plain = min(m["chunk_size"], m["size"] - idx * m["chunk_size"])
                    self.db.execute(
                        "INSERT INTO chunks (fid, idx, msg_id, size, enc_size, sha256)"
                        " VALUES (?, ?, ?, ?, ?, NULL)", (m["fid"], idx, entry.msg_id, plain, entry.size))
