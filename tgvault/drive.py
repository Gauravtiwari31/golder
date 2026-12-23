"""DriveVault: what a live drive needs on top of Vault, using the same log format.

* write()  streams a file of any size from a socket: nothing touches the local disk
* read()   any byte range, through a small in-RAM cache of decrypted chunks
* rename   a second commit record for the same fid (newest commit wins), so no re-upload
* folders  an empty marker file inside the folder, so empty folders survive a rebuild
* local    small files the file manager writes for itself (see mac.keep_local) stay in RAM
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .crypto import b64e, chunk_aad, seal
from .vault import P, Vault, VaultError, commit_aad, norm, run_all

log = logging.getLogger("tgvault")

DIR_MARK = ".tgvault-folder"
CACHE_CHUNKS = 4        # decrypted chunks kept in RAM for range reads
BLANK_DELAY = 10        # seconds an empty new file waits for its real content
BATCH = 8               # parallel messages for folder renames / deletes
LOCAL_MAX = 4 * 2**20   # a "file manager" file bigger than this is real data


@dataclass
class Node:
    path: str
    is_dir: bool
    size: int = 0
    mtime: float = 0.0
    fid: str = ""
    row: object = None

    @property
    def name(self) -> str:
        return PurePosixPath(self.path).name


@dataclass
class Transfer:
    """One upload, for the app's activity list."""
    path: str
    size: int | None
    parts: dict = field(default_factory=dict)      # chunk -> bytes sent
    state: str = "uploading"        # uploading | done | failed
    error: str = ""
    started: float = field(default_factory=time.time)

    @property
    def done(self) -> int:
        return sum(self.parts.values())


def parent(path: str) -> str:
    return str(PurePosixPath(path).parent)


async def batched(coros: list) -> None:
    for i in range(0, len(coros), BATCH):
        await run_all(coros[i:i + BATCH])


class DriveVault(Vault):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.log_lock = asyncio.Lock()      # commits, renames and deletes vs. a running rebuild
        self.up_slots = asyncio.Semaphore(self.workers)     # shared by all uploads: bounds RAM
        self.down_slots = asyncio.Semaphore(self.workers)
        self.cache: OrderedDict[tuple, asyncio.Task] = OrderedDict()
        self.transfers: list[Transfer] = []
        self.blanks: dict[str, float] = {}          # path -> mtime, see touch()
        self.local: dict[str, tuple[bytes, float]] = {}     # path -> (content, mtime), never uploaded
        self.keep_local = lambda path: False
        self.cache_chunks = CACHE_CHUNKS
        self._timers: dict[str, asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task] = set()

    # ---------- tree ----------
    def stat(self, path: str) -> Node | None:
        path = norm(path)
        if path == "/":
            return Node("/", True)
        if path in self.local:
            return self._local(path)
        if path in self.blanks:
            return Node(path, False, mtime=self.blanks[path])
        if row := self.index.latest(path):
            return self._file(row)
        if self.index.list(path + "/") or any(b.startswith(path + "/") for b in self.blanks):
            return Node(path, True)
        return None

    def children(self, path: str) -> list[Node]:
        base = "/" if norm(path) == "/" else norm(path) + "/"
        out: dict[str, Node] = {}
        for row in sorted(self.index.list(base), key=lambda r: r["commit_msg"]):    # newest copy wins
            head, _, rest = row["path"][len(base):].partition("/")
            if rest:
                out.setdefault(head, Node(base + head, True))
            elif head != DIR_MARK:
                out[head] = self._file(row)
        for b, mtime in self.blanks.items():
            if b.startswith(base):
                head, _, rest = b[len(base):].partition("/")
                out[head] = Node(base + head, bool(rest), mtime=mtime)
        out |= {p[len(base):]: self._local(p) for p in self.local if p.startswith(base) and "/" not in p[len(base):]}
        return sorted(out.values(), key=lambda n: n.path)

    @staticmethod
    def _file(row) -> Node:
        return Node(row["path"], False, row["size"], row["mtime"], row["fid"], row)

    def _local(self, path: str) -> Node:
        data, mtime = self.local[path]
        return Node(path, False, len(data), mtime, hashlib.sha256(data).hexdigest()[:16])

    def _check_target(self, path: str) -> None:
        if path == "/" or len(path.encode()) > 1024:
            raise VaultError("bad file name")
        up = self.stat(parent(path))
        if up is None or not up.is_dir:
            raise VaultError(f"folder {parent(path)} does not exist")

    # ---------- write ----------
    async def write(self, path: str, read, size: int | None = None, mtime: float | None = None) -> Node:
        """`await read(n)` returns n bytes, or fewer at the end. Replaces an existing file, and the
        old copy is removed only after the new one is committed."""
        path = norm(path)
        self._check_target(path)
        if (there := self.stat(path)) and there.is_dir:
            raise VaultError(f"{path} is a folder")
        if size is not None and size <= LOCAL_MAX and self.keep_local(path):
            data = await read(size) if size else b""
            if len(data) != size:
                raise VaultError("upload was cut off")
            self.local[path] = data, time.time() if mtime is None else mtime
            return self._local(path)
        self.local.pop(path, None)
        self._untimer(path)
        if mtime is None:
            mtime = self.blanks.get(path)
        t = Transfer(path, size)
        self._list(t)
        fid, whole, chunks = uuid.uuid4().hex, hashlib.sha256(), []
        try:
            total, n = await self._send_chunks(fid, read, whole, chunks, t)
            if size is not None and total != size:
                raise VaultError(f"upload was cut off ({total} of {size} bytes)")
        except BaseException as e:
            t.state, t.error = "failed", str(e) or type(e).__name__
            self._spawn(self._discard([c[1] for c in chunks]))      # if this fails too, gc finds them
            if path in self.blanks:
                if size != 0 and self.index.latest(path):       # the older version stays, not an empty file
                    del self.blanks[path]
                else:
                    self._arm(path)
            raise
        meta = {"fid": fid, "path": path, "size": total, "mtime": time.time() if mtime is None else mtime,
                "sha256": whole.hexdigest(), "chunk_size": self.chunk_size, "n": n, "ts": int(time.time())}
        try:
            async with self.log_lock:
                old = self.index.by_path(path)
                # From here chunks are never deleted on error: the commit may have reached Telegram.
                self.index.add_complete(meta, sorted(chunks), await self._commit(meta))
                self.blanks.pop(path, None)
                await self._remove_old(old)
        except BaseException as e:
            t.state, t.error = "failed", str(e) or type(e).__name__
            raise
        t.state = "done"
        return self._file(self.index.latest(path))

    def _list(self, t: Transfer) -> None:
        self.transfers = [x for x in self.transfers if x.state == "uploading"
                          or (x.path != t.path and x.started > time.time() - 3600)][-50:] + [t]

    def refuse(self, path: str, size: int, why: str) -> None:
        """Report a file the drive will not take, and drop its empty placeholder."""
        path = norm(path)
        self._untimer(path)
        self.blanks.pop(path, None)
        self._list(Transfer(path, size, state="failed", error=why))

    async def _send_chunks(self, fid, read, whole, chunks, t) -> tuple[int, int]:
        total = idx = 0
        try:
            async with asyncio.TaskGroup() as tg:
                while True:
                    await self.up_slots.acquire()       # before reading: at most `workers` chunks in RAM
                    task = None
                    try:
                        data = await read(self.chunk_size)
                        if data or idx == 0:            # an empty file is one empty chunk
                            whole.update(data)
                            total += len(data)
                            task = tg.create_task(self._send_one(fid, idx, data, chunks, t))
                            task.add_done_callback(lambda _: self.up_slots.release())
                            idx += 1
                    finally:
                        if task is None:
                            self.up_slots.release()
                    if len(data) < self.chunk_size:
                        break
        except BaseExceptionGroup as eg:
            raise eg.exceptions[0] from None
        return total, idx

    async def _send_one(self, fid, idx, data, chunks, t) -> None:
        blob = seal(self.key, data, chunk_aad(fid, idx))
        msg_id = await self.store.put_blob(
            blob, f"{fid}.{idx:05d}.bin", f"{P}:c:{fid}:{idx}",
            progress=lambda sent, _: t.parts.__setitem__(idx, min(sent, len(data))))
        chunks.append((idx, msg_id, len(data), len(blob), hashlib.sha256(data).hexdigest()))
        t.parts[idx] = len(data)

    async def _commit(self, meta: dict) -> int:
        sealed = b64e(seal(self.key, json.dumps(meta).encode(), commit_aad(meta["fid"])))
        return await self.store.put_text(f"{P}:commit:{meta['fid']}:{sealed}")

    async def _discard(self, msg_ids: list[int]) -> None:
        try:
            await self.store.delete(msg_ids)
        except Exception as e:
            log.warning("could not remove %d leftover message(s), gc will: %r", len(msg_ids), e)

    async def _remove_old(self, rows) -> None:
        """The replacement is already committed and wins, so a failure here must not fail the write."""
        try:
            rows = await self.still_there(rows)
        except Exception as e:
            log.warning("old copies not removed yet, the news could not be read: %r", e)
            return
        for row in rows:
            try:
                await self.rm_file(row)
            except Exception as e:
                log.warning("old copy of %s not removed yet: %r", row["path"], e)

    # ---------- empty files ----------
    # Windows creates every file empty first and sends the content a moment later. Holding the empty
    # one back briefly saves five Telegram messages per copied file.
    def touch(self, path: str, mtime: float | None = None) -> Node:
        path = norm(path)
        self._check_target(path)
        if self.keep_local(path):
            self.local[path] = b"", time.time() if mtime is None else mtime
            return self._local(path)
        self.blanks[path] = time.time() if mtime is None else mtime
        self._arm(path)
        return self.stat(path)

    def _arm(self, path: str) -> None:
        self._untimer(path)
        self._timers[path] = asyncio.get_running_loop().call_later(
            BLANK_DELAY, lambda: self._spawn(self._flush_quietly(path)))

    def _untimer(self, path: str) -> None:
        if handle := self._timers.pop(path, None):
            handle.cancel()

    async def _flush(self, path: str) -> None:
        if path in self.blanks:
            await self.write(path, _nothing, 0)

    async def _flush_quietly(self, path: str) -> None:
        try:
            await self._flush(path)         # on failure write() re-arms the timer
        except Exception as e:
            log.warning("empty file %s not saved yet: %r", path, e)

    def _spawn(self, coro) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        """Save what is still waiting in RAM."""
        for path in list(self.blanks):
            await self._flush_quietly(path)
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=30)

    def totals(self) -> tuple[int, int]:
        """(files, bytes) on the drive, folder markers not counted."""
        return tuple(self.index.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM files WHERE status = 'complete'"
            " AND substr(path, ?) != ?", (-len(DIR_MARK) - 1, "/" + DIR_MARK)).fetchone())

    @property
    def busy(self) -> int:
        return sum(t.state == "uploading" for t in self.transfers) + len(self.blanks)

    # ---------- read ----------
    async def open(self, node: Node, start: int = 0, end: int | None = None):
        if node.path in self.local:
            yield self.local[node.path][0][start:end]
        elif node.row is not None:
            async for data in self.read(node.row, start, end):
                yield data

    async def read(self, row, start: int = 0, end: int | None = None):
        """Yield the plaintext of [start, end). Every chunk is authenticated before it is used."""
        end = row["size"] if end is None else min(end, row["size"])
        if start >= end:
            return
        chunks, cs = self.index.chunks(row["fid"]), row["chunk_size"]
        if len(chunks) != row["n_chunks"]:
            raise VaultError("index is missing chunks: refresh the file list")
        last = (end - 1) // cs
        for idx in range(start // cs, last + 1):
            task = self._chunk(row["fid"], chunks[idx])
            if idx < last:
                self._chunk(row["fid"], chunks[idx + 1])        # read ahead
            data = await asyncio.shield(task)                   # other readers may share this download
            yield memoryview(data)[max(0, start - idx * cs):end - idx * cs]

    def _chunk(self, fid: str, c) -> asyncio.Task:
        key = (fid, c["idx"])
        if key not in self.cache:
            self.cache[key] = task = asyncio.get_running_loop().create_task(self._fetch(fid, c))

            def finished(t):
                if t.cancelled() or t.exception():              # never cache a failure
                    if self.cache.get(key) is t:
                        del self.cache[key]
            task.add_done_callback(finished)
            while len(self.cache) > self.cache_chunks:
                self.cache.popitem(last=False)
        self.cache.move_to_end(key)
        return self.cache[key]

    async def _fetch(self, fid: str, c) -> bytes:
        async with self.down_slots:
            return await self._get_chunk(fid, c)

    # ---------- folders, rename, delete ----------
    async def mkdir(self, path: str) -> None:
        path = norm(path)
        self._check_target(path)
        if self.stat(path):
            raise VaultError(f"{path} already exists")
        await self._mark(path)

    async def _mark(self, path: str) -> None:
        fid, chunks = uuid.uuid4().hex, []
        await self._send_one(fid, 0, b"", chunks, Transfer(path, 0))
        now = time.time()
        meta = {"fid": fid, "path": f"{path}/{DIR_MARK}", "size": 0, "mtime": now, "n": 1, "ts": int(now),
                "sha256": hashlib.sha256().hexdigest(), "chunk_size": self.chunk_size}
        async with self.log_lock:
            self.index.add_complete(meta, chunks, await self._commit(meta))

    async def _keep_parent(self, path: str) -> None:
        """Deleting the last file must not make its folder vanish."""
        up = parent(path)
        if up != "/" and self.stat(up) is None:
            await self._mark(up)

    async def _recommit(self, row, path: str, mtime: float | None = None) -> None:
        meta = {k: row[k] for k in ("fid", "size", "mtime", "sha256", "chunk_size", "ts")}
        meta |= {"path": path, "n": row["n_chunks"]}
        if mtime is not None:
            meta["mtime"] = mtime
        self.index.recommit(row["fid"], path, meta["mtime"], await self._commit(meta))
        await self._discard([row["commit_msg"]])        # the newer commit already wins

    async def set_mtime(self, path: str, mtime: float) -> None:
        path = norm(path)
        if path in self.local:
            self.local[path] = self.local[path][0], mtime
            return
        if path in self.blanks:
            self.blanks[path] = mtime
            return
        async with self.log_lock:
            row = self.index.latest(path)
            if row and abs(row["mtime"] - mtime) >= 2:
                await self._recommit(row, path, mtime)

    async def rename(self, src: str, dst: str) -> None:
        src, dst = norm(src), norm(dst)
        self._check_target(dst)
        node, there = self.stat(src), self.stat(dst)
        if node is None or src == "/":
            raise VaultError(f"{src} not found")
        if src == dst:
            return
        if (dst + "/").startswith(src + "/"):
            raise VaultError("cannot move a folder into itself")
        if there and (there.is_dir or node.is_dir):
            raise VaultError(f"{dst} already exists")
        self.local.pop(dst, None)
        for p in [p for p in self.local if p == src or p.startswith(src + "/")]:
            data, mtime = self.local.pop(p)
            if node.is_dir or self.keep_local(dst):
                self.local[dst + p[len(src):]] = data, mtime
            else:                                       # it becomes a normal file
                await self.write(dst, _once(data), len(data), mtime)
                return
        for b in [b for b in self.blanks if b == src or b.startswith(src + "/")]:
            self._untimer(b)
            self.blanks[dst + b[len(src):]] = self.blanks.pop(b)
            self._arm(dst + b[len(src):])
        async with self.log_lock:
            if node.is_dir:
                await batched([self._recommit(r, dst + r["path"][len(src):])
                               for r in self.index.list(src + "/")])
            elif rows := self.index.by_path(src):       # no rows: it was only a blank
                row, old = rows[0], self.index.by_path(dst) + rows[1:]
                if old:                                 # do not replace a file by one that is gone
                    row = next(iter(await self.still_there([row])), None)
                    if row is None:
                        raise VaultError(f"{src} was renamed or deleted on another device")
                await self._recommit(row, dst)
                await self._remove_old(old)
        await self._keep_parent(src)

    async def remove(self, path: str) -> None:
        path = norm(path)
        if path == "/":
            raise VaultError("refusing to delete the whole drive")
        found = False
        for p in [p for p in self.local if p == path or p.startswith(path + "/")]:
            del self.local[p]
            found = True
        for b in [b for b in self.blanks if b == path or b.startswith(path + "/")]:
            self._untimer(b)
            del self.blanks[b]
            found = True
        async with self.log_lock:
            rows = self.index.by_path(path) + self.index.list(path + "/")
            there = await self.still_there(rows, path)
            self.check_moved(path, rows, there)
            await batched([self.rm_file(r) for r in there])
        if not rows and not found:
            raise VaultError(f"{path} not found")
        await self._keep_parent(path)

    # ---------- recovery ----------
    async def rebuild(self) -> list[str]:
        async with self.log_lock:
            return await super().rebuild()

    async def gc(self, grace, *, delete: bool = False) -> list[int]:
        async with self.log_lock:
            return await super().gc(grace, delete=delete)


async def _nothing(_n: int) -> bytes:
    return b""


def _once(data: bytes):
    rest = [data]

    async def read(_n: int) -> bytes:
        return rest.pop() if rest else b""
    return read
