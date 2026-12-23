"""Pieces of files for the viewers of the phone app: kept on disk still encrypted, shared, and dropped when unused."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import logging
import os
import shutil
from collections import Counter, OrderedDict
from pathlib import Path

from .vault import VaultError

log = logging.getLogger("tgvault")
CAP = 500 * 2**20           # bytes on disk
MEMORY = 40 * 2**20         # decrypted bytes kept ready, next to those being sent
LINGER = 2                  # seconds: a jump inside a video closes one connection and opens the next
OFFLINE = 8                 # seconds without a connection before a viewer says so


class Offline(Exception):
    pass


class Incomplete(VaultError):
    """The file list was read while another device was still writing it."""


class Gone(Exception):
    """The page does not wait for the answer any more."""


class Kept:
    """The Store, plus the pieces that were looked at, in the app's cache folder, encrypted as they came.

    Only `wanted` pieces are kept, so saving a large file to the phone does not push the others out."""
    def __init__(self, store, folder: Path, key: bytes):
        self.store, self.wanted, self.got = store, set(), {}
        # A name of its own for every vault: message numbers repeat in another account.
        self.folder = folder / hmac.new(key, b"pieces", hashlib.sha256).hexdigest()[:16]
        for old in folder.glob("*"):
            if old != self.folder:
                shutil.rmtree(old, ignore_errors=True)
        self.folder.mkdir(parents=True, exist_ok=True)
        # The pretend accounts of the tests may not report progress.
        self.tells = "progress" in inspect.signature(store.get_blob).parameters

    def __getattr__(self, name):
        return getattr(self.store, name)

    def has(self, msg_id: int) -> bool:
        return (self.folder / str(msg_id)).exists()

    async def get_blob(self, msg_id: int, progress=None) -> bytes:
        if msg_id not in self.wanted:
            return await self.fetch(msg_id, progress)
        data = await asyncio.to_thread(self.load, msg_id)
        if data is None:
            data = await self.fetch(msg_id, progress)
            try:
                await asyncio.to_thread(self.save, msg_id, data)
            except OSError as e:            # a full phone still shows the file
                log.warning("piece not kept: %r", e)
        return data

    async def fetch(self, msg_id: int, progress=None) -> bytes:
        def tell(done: int, total: int) -> None:
            self.got[msg_id] = done
            if progress:
                progress(done, total)
        try:
            return await self.store.get_blob(msg_id, **({"progress": tell} if self.tells else {}))
        finally:
            self.got.pop(msg_id, None)

    def forget(self, msg_id: int) -> None:
        (self.folder / str(msg_id)).unlink(missing_ok=True)

    def size(self) -> int:
        return sum(f.stat().st_size for f in self.folder.glob("*"))

    def clear(self) -> None:
        for f in self.folder.glob("*"):
            f.unlink(missing_ok=True)

    async def delete(self, msg_ids: list[int]) -> None:
        for i in msg_ids:
            self.forget(i)
        await self.store.delete(msg_ids)

    def load(self, msg_id: int) -> bytes | None:
        path = self.folder / str(msg_id)
        try:
            data = path.read_bytes()
            os.utime(path)                  # used just now
        except OSError:
            return None
        if hashlib.sha256(data[32:]).digest() == data[:32]:
            return data[32:]
        path.unlink(missing_ok=True)
        return None

    def save(self, msg_id: int, data: bytes) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)      # Android may have cleared the cache
        part = self.folder / f"{msg_id}.part"
        try:
            with part.open("wb") as f:
                f.write(hashlib.sha256(data).digest())
                f.write(data)
            os.replace(part, self.folder / str(msg_id))
        finally:
            part.unlink(missing_ok=True)
        self.trim()

    def trim(self) -> None:
        files = sorted((f.stat().st_mtime, f.stat().st_size, f.path) for f in os.scandir(self.folder))
        used = sum(size for _, size, _ in files)
        room = min(CAP, (shutil.disk_usage(self.folder).free + used) // 10)
        for _, size, path in files[:-1]:                    # the newest one is being looked at
            if used <= room:
                break
            Path(path).unlink(missing_ok=True)
            used -= size


class Pieces:
    """Reads files for the viewers. A piece that nobody waits for any more is not fetched to its end."""
    def __init__(self, vault, kept: Kept, online):
        self.vault, self.kept, self.online = vault, kept, online
        self.users: Counter = Counter()
        self.tasks: dict[tuple, asyncio.Task] = {}
        self.ready: OrderedDict[tuple, bytes] = OrderedDict()
        self.whole: Counter = Counter()         # fid -> bytes read by all(), for the progress

    async def read(self, row, start: int = 0, end: int | None = None, gone=lambda: False, ahead: bool = True):
        """Yields the plaintext of [start, end). Every piece is authenticated before it is used."""
        end = row["size"] if end is None else min(end, row["size"])
        if start >= end:
            return
        fid, size, chunks = row["fid"], row["chunk_size"], self.vault.index.chunks(row["fid"])
        if len(chunks) != row["n_chunks"]:
            raise Incomplete("The file list is not complete. Refresh it and try again.")
        held, last = [], (end - 1) // size
        try:
            for idx in range(start // size, last + 1):
                if (fid, idx) not in held:
                    held.append(self.hold(fid, chunks[idx]))
                data = await self.wait(fid, chunks[idx], gone)
                if ahead and idx < last:                    # only now, so the first one gets the whole line
                    held.append(self.hold(fid, chunks[idx + 1]))
                yield memoryview(data)[max(0, start - idx * size):end - idx * size]
                self.release(held.pop(0))
        finally:
            for key in held:
                self.release(key)

    async def all(self, row, gone=lambda: False, put=None) -> bytes:
        """The whole file, or b"" when `put` takes it piece by piece."""
        out, fid = [], row["fid"]
        self.whole[fid] = 0
        try:
            async for data in self.read(row, gone=gone):
                await asyncio.to_thread(put or out.append, data)
                self.whole[fid] += len(data)
        finally:
            del self.whole[fid]
        return b"".join(out)

    def progress(self, row) -> dict:
        """How far the file, or the piece a video waits for, has come."""
        fid = row["fid"]
        part = next((c for c in self.vault.index.chunks(fid) if (fid, c["idx"]) in self.tasks), None)
        got = min(self.kept.got.get(part["msg_id"], 0), part["size"]) if part else 0
        if fid in self.whole:
            return {"done": self.whole[fid] + got, "of": row["size"]}
        return {"done": got, "of": part["size"] if part else 0}

    # ---------------------------------------------------------------- one piece
    def hold(self, fid: str, c) -> tuple:
        key = (fid, c["idx"])
        self.users[key] += 1
        self.start(key, c)
        return key

    def start(self, key: tuple, c) -> None:
        if key not in self.ready and key not in self.tasks:
            self.kept.wanted.add(c["msg_id"])
            task = self.tasks[key] = asyncio.create_task(self.fetch(key[0], c))
            task.add_done_callback(lambda t: self.finished(key, t))

    async def fetch(self, fid: str, c) -> bytes:
        try:
            if self.kept.has(c["msg_id"]):          # no reason to queue behind the slow ones
                return await self.vault._get_chunk(fid, c)
            return await self.vault._fetch(fid, c)
        except VaultError:                          # what arrived is damaged: ask Telegram again the next time
            self.kept.forget(c["msg_id"])
            raise
        except ValueError as e:                     # cut off so short that there is nothing to open
            self.kept.forget(c["msg_id"])
            raise VaultError(f"chunk {c['idx']} is cut off") from e

    def finished(self, key: tuple, task: asyncio.Task) -> None:
        if self.tasks.get(key) is task:
            del self.tasks[key]
        if not task.cancelled() and not task.exception():
            self.ready[key] = task.result()
            self.tidy()

    async def wait(self, fid: str, c, gone) -> bytes:
        key, quiet = (fid, c["idx"]), 0
        while True:
            if key in self.ready:
                self.ready.move_to_end(key)
                return self.ready[key]
            self.start(key, c)                      # reading it ahead may have failed
            task = self.tasks[key]
            done, _ = await asyncio.wait([task], timeout=0.5)
            if done and not task.cancelled():
                return task.result()
            if gone():
                raise Gone
            quiet = 0 if self.online() else quiet + 0.5     # the store itself goes on trying for minutes
            if quiet >= OFFLINE:
                self.stop(key)                      # "Try again" starts a new download
                raise Offline

    def release(self, key: tuple) -> None:
        self.users[key] -= 1
        if self.users[key] <= 0:
            asyncio.get_running_loop().call_later(LINGER, self.drop, key)
        self.tidy()

    def drop(self, key: tuple) -> None:
        if self.users[key] <= 0:
            del self.users[key]
            self.stop(key)

    def stop(self, key: tuple) -> None:
        if task := self.tasks.pop(key, None):
            task.cancel()

    def tidy(self) -> None:
        """Pieces in use stay, the others only as long as there is room."""
        used = sum(map(len, self.ready.values()))
        for key in list(self.ready):
            if used <= MEMORY:
                break
            if self.users[key] <= 0:
                used -= len(self.ready.pop(key))

    def close(self) -> None:
        for task in self.tasks.values():
            task.cancel()
        self.ready.clear()
