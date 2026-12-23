"""Vault logic. The Telegram channel is an append-only LOG (source of truth);
the SQLite index is a CACHE built from it (`rebuild` regenerates it).

Records (message text or document caption), oldest first in the channel:
    tgv1:header:<json>        KDF params + salt + key check (first record, not secret)
    tgv1:c:<fid>:<idx>        caption of one encrypted chunk (a document)
    tgv1:commit:<fid>:<b64>   file is complete; b64 = sealed JSON (path, size, sha256, ...)
    tgv1:tomb:<fid>           file deleted
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag

from .crypto import b64d, b64e, chunk_aad, open_sealed, seal
from .index import Index
from .store import MissingMessage, Store

P = "tgv1"  # record prefix; bump it if the format ever changes
log = logging.getLogger("tgvault")


class VaultError(Exception):
    pass


def norm(path: str) -> str:
    """Remote paths are POSIX, absolute, no '..':  'docs\\a.pdf' -> '/docs/a.pdf'."""
    parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts:
        raise VaultError("'..' is not allowed in remote paths")
    return "/" + "/".join(parts)


def parse(text: str) -> tuple[str, str] | None:
    parts = text.split(":", 2)
    return (parts[1], parts[2]) if len(parts) == 3 and parts[0] == P else None


def header_record(header: dict) -> str:
    return f"{P}:header:{json.dumps(header)}"


def commit_aad(fid: str) -> bytes:
    return f"{P}:commit:{fid}".encode()


async def read_header(store: Store) -> dict | None:
    async for e in store.scan():
        rec = parse(e.text)
        if rec and rec[0] == "header":
            return json.loads(rec[1])
    return None


async def run_all(coros: list) -> list:
    """Run concurrently; the first failure cancels the rest and is re-raised as-is."""
    try:
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(c) for c in coros]
    except BaseExceptionGroup as eg:
        raise eg.exceptions[0] from None
    return [t.result() for t in tasks]


# ---------------------------------------------------------------- log replay
@dataclass
class LogState:
    header: dict | None = None
    chunks: dict = field(default_factory=dict)    # fid -> {idx: [Entry, ...]}
    commits: dict = field(default_factory=dict)   # fid -> [(Entry, meta), ...]
    tombs: set = field(default_factory=set)       # deleted fids
    bad: list = field(default_factory=list)       # unreadable records: reported, never auto-deleted
    last: int = 0                                 # newest message that was read


async def scan_log(store: Store, key: bytes) -> LogState:
    st = LogState()
    async for e in store.scan():
        st.last = e.msg_id
        rec = parse(e.text)
        if rec is None:
            continue                               # service messages, stray posts
        kind, rest = rec
        try:
            if kind == "header" and st.header is None:
                st.header = json.loads(rest)
            elif kind == "c":
                fid, idx = rest.split(":")
                st.chunks.setdefault(fid, {}).setdefault(int(idx), []).append(e)
            elif kind == "commit":
                fid, blob = rest.split(":", 1)
                meta = json.loads(open_sealed(key, b64d(blob), commit_aad(fid)))
                st.commits.setdefault(fid, []).append((e, meta))
            elif kind == "tomb":
                st.tombs.add(rest)
        except (ValueError, InvalidTag):
            st.bad.append(e)
    return st


def live_files(st: LogState) -> tuple[list[dict], list[str], set[str]]:
    """Committed + not deleted + every chunk present. Returns (files, problems, broken_fids)."""
    files, problems, broken = [], [], set()
    for fid, recs in st.commits.items():
        if fid in st.tombs:
            continue
        commit, meta = max(recs, key=lambda r: r[0].msg_id)        # duplicate commits: newest wins
        have = st.chunks.get(fid, {})
        missing = [i for i in range(meta["n"]) if i not in have]
        if missing:
            problems.append(f"{meta['path']}: missing chunks {missing[:10]}")
            broken.add(fid)
            continue
        picked = {i: max(have[i], key=lambda e: e.msg_id) for i in range(meta["n"])}
        files.append({"meta": meta, "commit": commit, "chunks": picked})
    return files, problems, broken


# ---------------------------------------------------------------- the vault
@dataclass
class Vault:
    store: Store
    index: Index
    key: bytes
    chunk_size: int
    workers: int = 3
    seen: int = 0           # the index knows every rename and delete up to this message

    # ---------- upload ----------
    async def put(self, local: Path, remote: str, *, force: bool = False, restart: bool = False) -> str:
        remote = norm(remote)
        if len(remote.encode()) > 1024:
            raise VaultError("remote path too long (max 1024 bytes)")
        st = local.stat()
        n = max(1, math.ceil(st.st_size / self.chunk_size))   # empty file = 1 empty chunk
        old = self.index.by_path(remote)
        if old and not force:
            raise VaultError(f"{remote} already exists (use --force to replace it)")

        pend = self.index.pending(remote)
        if pend and not restart and (pend["size"], pend["chunk_size"]) == (st.st_size, self.chunk_size):
            fid = pend["fid"]                                   # resume
        else:
            if pend:
                self.index.drop_file(pend["fid"])               # its chunks become gc garbage
            fid = uuid.uuid4().hex
            self.index.start_file(fid, remote, st.st_size, st.st_mtime, self.chunk_size, n)
        done = {c["idx"]: c["sha256"] for c in self.index.chunks(fid)}

        whole, total = hashlib.sha256(), 0
        with local.open("rb") as f:
            for start in range(0, n, self.workers):
                todo = []
                for idx in range(start, min(n, start + self.workers)):
                    data = f.read(self.chunk_size)
                    whole.update(data)
                    total += len(data)
                    digest = hashlib.sha256(data).hexdigest()
                    if idx in done:                             # uploaded in an earlier run
                        if done[idx] != digest:
                            raise VaultError("file changed since the partial upload: rerun with --restart")
                        continue
                    todo.append(self._put_chunk(fid, idx, n, data, digest, remote))
                await run_all(todo)                             # max `workers` chunks in RAM
        if total != st.st_size:
            raise VaultError("file changed while uploading: rerun with --restart")

        meta = {"fid": fid, "path": remote, "size": st.st_size, "mtime": st.st_mtime,
                "sha256": whole.hexdigest(), "chunk_size": self.chunk_size, "n": n,
                "ts": int(time.time())}
        sealed = b64e(seal(self.key, json.dumps(meta).encode(), commit_aad(fid)))
        commit_msg = await self.store.put_text(f"{P}:commit:{fid}:{sealed}")   # THE commit point
        self.index.complete(fid, meta["sha256"], commit_msg, meta["ts"])
        for row in await self.still_there(old):                 # --force: old copy goes only now
            await self.rm_file(row)
        return fid

    async def _put_chunk(self, fid: str, idx: int, n: int, data: bytes, digest: str, label: str) -> None:
        blob = seal(self.key, data, chunk_aad(fid, idx))
        msg_id = await self.store.put_blob(blob, f"{fid}.{idx:05d}.bin", f"{P}:c:{fid}:{idx}")
        self.index.add_chunk(fid, idx, msg_id, len(data), len(blob), digest)
        log.info("%s  %d/%d", label, idx + 1, n)

    # ---------- download ----------
    async def _stream(self, row):
        """Yield plaintext chunks in order. Raises VaultError on any integrity problem."""
        fid = row["fid"]
        chunks = self.index.chunks(fid)
        if len(chunks) != row["n_chunks"]:
            raise VaultError("index is missing chunks: run `tgvault rebuild`")
        whole = hashlib.sha256()
        for start in range(0, len(chunks), self.workers):
            window = chunks[start:start + self.workers]
            for data in await run_all([self._get_chunk(fid, c) for c in window]):
                whole.update(data)
                yield data
        if whole.hexdigest() != row["sha256"]:
            raise VaultError("whole-file sha256 mismatch")

    async def _get_chunk(self, fid: str, c) -> bytes:
        try:
            blob = await self.store.get_blob(c["msg_id"])
        except MissingMessage:
            raise VaultError(f"chunk {c['idx']} is gone from Telegram (try `tgvault rebuild`)") from None
        try:
            return open_sealed(self.key, blob, chunk_aad(fid, c["idx"]))
        except InvalidTag:
            raise VaultError(f"chunk {c['idx']} failed authentication (corrupt, tampered or swapped)") from None

    async def get(self, remote: str, dest: Path, *, force: bool = False) -> None:
        row = self.index.latest(norm(remote))
        if row is None:
            raise VaultError(f"{remote} not found")
        if dest.exists() and not force:
            raise VaultError(f"{dest} already exists (use --force)")
        part = dest.with_name(dest.name + ".part")
        try:
            with part.open("wb") as out:
                async for data in self._stream(row):
                    out.write(data)
            os.replace(part, dest)          # dest appears only after the full check passed
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        os.utime(dest, (row["mtime"], row["mtime"]))

    # ---------- list / delete / check ----------
    def ls(self, prefix: str = "/"):
        return self.index.list(prefix)

    async def rm(self, remote: str) -> int:
        rows = self.index.by_path(norm(remote))
        if not rows:
            raise VaultError(f"{remote} not found")
        there = await self.still_there(rows)
        self.check_moved(remote, rows, there)
        for row in there:
            await self.rm_file(row)
        return len(there)

    # Another device may have renamed a file since the list was read. The file id stays the same, so deleting
    # "the old copy at this path" would delete the renamed file. That is why the news is read before every delete.
    async def catch_up(self) -> None:
        """Learn what happened to the files in the index. New files are left to `rebuild`."""
        async for e in self.store.scan(self.seen):
            kind, rest = parse(e.text) or ("", "")
            fid, _, blob = rest.partition(":")
            row = self.index.by_fid(fid) if kind in ("commit", "tomb") else None
            if row and kind == "tomb":
                self.index.drop_file(fid)
            elif row and e.msg_id > row["commit_msg"]:
                try:
                    meta = json.loads(open_sealed(self.key, b64d(blob), commit_aad(fid)))
                except (ValueError, InvalidTag):
                    log.warning("unreadable record in message %d", e.msg_id)
                else:
                    self.index.recommit(fid, meta["path"], meta["mtime"], e.msg_id)
            self.seen = e.msg_id

    async def still_there(self, rows, folder: str | None = None) -> list:
        """The rows that no other device has moved or deleted, as they are now. Inside `folder` they may move."""
        if not rows:
            return []
        await self.catch_up()
        now = [(row, self.index.by_fid(row["fid"])) for row in rows]
        return [new for row, new in now if new and (
            new["path"] == row["path"] or folder and new["path"].startswith(folder + "/"))]

    def check_moved(self, path: str, rows, there) -> None:
        if not there and any(self.index.by_fid(row["fid"]) for row in rows):
            raise VaultError(f"{path} was renamed or moved on another device, so it was not deleted")

    async def rm_file(self, row) -> None:
        fid = row["fid"]
        await self.store.put_text(f"{P}:tomb:{fid}")            # 1. log the delete first
        ids = [c["msg_id"] for c in self.index.chunks(fid)] + [row["commit_msg"]]
        await self.store.delete(ids)                            # 2. free the space
        self.index.drop_file(fid)                               # 3. update the cache

    async def verify(self, prefix: str = "/", deep: bool = False) -> list[str]:
        problems = []
        for row in self.index.list(prefix):
            chunks = self.index.chunks(row["fid"])
            try:
                if deep:                                        # download + decrypt + hash
                    async for _ in self._stream(row):
                        pass
                else:                                           # cheap: messages exist, sizes match
                    if len(chunks) != row["n_chunks"]:
                        raise VaultError("index is missing chunks")
                    sizes = await self.store.sizes([c["msg_id"] for c in chunks])
                    bad = [c["idx"] for c in chunks if sizes.get(c["msg_id"]) != c["enc_size"]]
                    if bad:
                        raise VaultError(f"missing or wrong-size chunks {bad[:10]}")
            except VaultError as e:
                problems.append(f"{row['path']}: {e}")
        return problems

    # ---------- recovery ----------
    async def rebuild(self) -> list[str]:
        st = await scan_log(self.store, self.key)
        files, problems, _ = live_files(st)
        self.index.replace_complete(files)
        self.seen = st.last
        return problems + [f"unreadable record in message {e.msg_id}" for e in st.bad]

    async def gc(self, grace: timedelta, *, delete: bool = False) -> list[int]:
        """Messages no live file needs. Rebuilds first, so the index never points at a
        message gc removes. `grace` protects uploads still running on another device."""
        st = await scan_log(self.store, self.key)
        files, _, broken = live_files(st)
        self.index.replace_complete(files)
        self.seen = st.last
        keep = {f["commit"].msg_id for f in files}
        for f in files:
            keep.update(e.msg_id for e in f["chunks"].values())
        protect = broken | self.index.pending_fids()           # never auto-delete these
        cutoff = datetime.now(timezone.utc) - grace
        junk = []
        for fid, by_idx in st.chunks.items():
            if fid not in protect:
                junk += [e.msg_id for es in by_idx.values() for e in es
                         if e.msg_id not in keep and e.date < cutoff]
        for fid, recs in st.commits.items():
            if fid not in protect:
                junk += [e.msg_id for e, _ in recs if e.msg_id not in keep and e.date < cutoff]
        if delete:
            await self.store.delete(junk)
        return sorted(junk)
