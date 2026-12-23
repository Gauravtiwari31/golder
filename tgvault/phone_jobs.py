"""The phone's uploads and downloads: queue, network, daily limit, notification. A part of PhoneApp (phone.py)."""
from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import re
import shutil
import time
import uuid
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from telethon import errors

from .app import Refused
from .drive import DIR_MARK
from .vault import P, VaultError

log = logging.getLogger("tgvault")
DAY = 24 * 3600
GB = 2**30
PAUSES = 15, 60, 120, 300, 600, 900, 1800, 1800     # seconds before a transfer without connection is tried again
ACTIVE = "waiting", "running", "paused"
SHOWN = 200                 # more rows than this are only counted
SPARE_ROOM = 200 * 2**20    # a download never fills the phone to the last byte
OPENED_FOR = 600            # seconds another app gets to read a shared file before the next one may replace it

JOB: ContextVar[Job | None] = ContextVar("JOB", default=None)       # the transfer that the current task works for


@dataclass(eq=False)
class Job:
    kind: str                   # up | down | open | share
    name: str
    path: str                   # up: the folder; otherwise the file in the vault
    uri: str = ""               # up: where Android keeps the file
    size: int | None = None
    mtime: float | None = None
    keep: bool = False          # Android lets us read `uri` again after a restart
    sub: str = ""               # down: folder below Download/Golder
    id: str = ""
    done: int = 0
    state: str = "waiting"      # waiting | running | paused | done | failed
    error: str = ""
    fid: str = ""               # down, open, share: the file, whatever it is called by now
    fids: list = field(default_factory=list)        # share: several files
    target: str = ""            # up: the path in the vault, once the upload has begun
    begun: float = 0
    out: str = ""               # down: Android's unfinished file
    tries: int = 0
    again: float = 0            # not before this time
    # Only while it runs:
    parts: dict = field(default_factory=dict)       # piece -> bytes that were sent or received
    sent: list = field(default_factory=list)        # the messages with its pieces
    marks: deque = field(default_factory=lambda: deque(maxlen=12))      # (time, done), one a second, for the speed
    moved: float = 0            # when `done` last changed

    @property
    def side(self) -> str:
        """Each side has its own queue. What the user wants to open never waits behind a long download."""
        return self.kind if self.kind in ("up", "down") else "now"

    @property
    def speed(self) -> int:
        if len(self.marks) < 2:
            return 0
        (t0, d0), (t1, d1) = self.marks[0], self.marks[-1]
        return max(0, int((d1 - d0) / (t1 - t0))) if t1 > t0 else 0

    def begin(self) -> None:
        self.done, self.error, self.again, self.moved = 0, "", 0, time.time()
        for x in (self.parts, self.sent, self.marks):
            x.clear()


SAVED = ("kind", "name", "path", "uri", "size", "mtime", "keep", "sub", "id", "state", "error", "fid", "target", "begun", "out")


class NameTaken(Exception):
    """Another file got this name while ours was on its way."""


class Held:
    """The account's store with a gate in front: transfers can wait in the middle of a piece, and every piece tells
    how far it is. Files that are only looked at pass without waiting."""

    def __init__(self, store, jobs: Jobs):
        self.store, self.jobs = store, jobs

    def __getattr__(self, name):
        return getattr(self.store, name)

    def follow(self, job: Job, piece, size: int | None, progress):
        class Gate:                         # not a coroutine, because only Telethon waits for it
            def __await__(_):
                return self.jobs.gate(job).__await__()

        def told(moved: int, total: int):
            job.parts[piece] = min(moved, total if size is None else size)
            if progress:
                progress(moved, total)
            return Gate() if self.jobs.held(job.side) else None
        return told

    async def put_blob(self, data: bytes, name: str, caption: str, progress=None) -> int:
        if (job := JOB.get()) is None:
            return await self.store.put_blob(data, name, caption, progress)
        await self.jobs.gate(job)
        msg_id = await self.store.put_blob(data, name, caption, self.follow(job, name, len(data), progress))
        job.parts[name] = len(data)
        job.sent.append(msg_id)
        return msg_id

    async def get_blob(self, msg_id: int, progress=None) -> bytes:
        if (job := JOB.get()) is None:
            return await self.store.get_blob(msg_id, progress)
        await self.jobs.gate(job)
        data = await self.store.get_blob(msg_id, self.follow(job, msg_id, None, progress))
        job.parts[msg_id] = len(data)
        return data

    async def put_text(self, text: str) -> int:
        job = JOB.get()
        # The vault is about to finish the upload and would replace a file that got this name meanwhile.
        if job and job.kind == "up" and text.startswith(f"{P}:commit:") and self.jobs.vault.stat(job.target):
            raise NameTaken(job.target)
        return await self.store.put_text(text)


class Jobs:
    def jobs_init(self) -> None:
        self.bell = asyncio.Event()             # rings when anything about the transfers changes
        self.running: dict[str, asyncio.Task] = {}
        self.pumps: list[asyncio.Task] = []
        self.net = "free"                       # free | metered | none, from Android
        self.overtime = False                   # Android ended the service after six hours
        self.said = ""                          # what the notification shows
        self.batch = {"up": 0, "down": 0, "failed": 0}      # finished since the phone was idle
        self.unsaved = False
        self.saved_at = self.temp_at = 0.0
        self.temp_bytes = 0
        self.jobs = self.load_jobs()
        try:                                    # [time, bytes] of the last day's uploads
            self.sent = json.loads((self.home / "sent.json").read_text())
        except (OSError, ValueError):
            self.sent = []

    def jobs_state(self) -> dict:
        now, jobs = time.time(), self.jobs
        if len(jobs) > SHOWN:                   # the next ones in the queue and the newest results
            by = {s: [j for j in jobs if j.state == s] for s in (*ACTIVE, "failed", "done")}
            some = {j.id for j in (*by["running"], *by["paused"][:40], *by["waiting"][:80], *by["failed"][-40:],
                                   *by["done"][-30:])}
            jobs = [j for j in jobs if j.id in some]
        return {"limit": self.limit, "sentToday": sum(x[1] for x in self.sent if x[0] > now - DAY),
                "pausedUntil": self.paused_until(), "wifiOnly": self.wifi_only, "hold": self.held("up"),
                "jobCounts": {s: sum(j.state == s for j in self.jobs) for s in (*ACTIVE, "failed", "done")},
                "jobBytes": sum(max(0, (j.size or 0) - j.done) for j in self.jobs if j.state in ACTIVE),
                "temp": self.temp_size(),
                "jobs": [{k: getattr(j, k) for k in ("id", "kind", "name", "size", "done", "state", "error")}
                         | ({"speed": j.speed, "still": now - j.moved > 20} if j.state == "running" else {})
                         | ({"again": j.again} if j.state == "waiting" and j.again > now else {})
                         | ({"path": j.target, "fid": j.fid} if j.state == "done" and j.kind == "up" else {}) for j in reversed(jobs)]}

    # ---------------------------------------------------------------- daily limit
    # Telegram publishes no safe amount. A pause between days is simply gentler than sending everything at once.
    @property
    def limit(self) -> int:
        """GB per 24 hours, 0 = no limit."""
        return self.settings.get("upload_limit", 20)

    def paused_until(self) -> float | None:
        self.sent = [x for x in self.sent if x[0] > time.time() - DAY]
        total = sum(x[1] for x in self.sent)
        if not self.limit or total < self.limit * GB:
            return None
        for when, size in self.sent:            # the moment enough of it is a day old
            total -= size
            if total < self.limit * GB:
                return when + DAY
        return None

    async def on_limit(self, gb: int) -> None:
        if gb not in (0, 10, 20, 50):
            raise Refused("Choose one of the offered limits.")
        self.save_settings(upload_limit=gb)
        self.ring()

    # ---------------------------------------------------------------- network and pause
    @property
    def wifi_only(self) -> bool:
        return self.settings.get("wifi_only", False)

    async def on_wifi_only(self, on: bool) -> None:
        self.save_settings(wifi_only=bool(on))
        self.ring()

    def network(self, kind: str) -> None:
        """From Android, whenever the connection changes."""
        if kind != self.net:
            if self.net == "none":
                self.try_now()
            self.net = kind
            self.ring()

    def try_now(self) -> None:
        for j in self.jobs:
            j.again = 0

    def held(self, side: str) -> str:
        """Why nothing on this side moves now, or an empty text."""
        if side != "now":
            if self.settings.get("paused"):
                return "paused"
            if self.overtime:
                return "overtime"
        if self.net == "none":
            return "offline"
        return "wifi" if side != "now" and self.wifi_only and self.net == "metered" else ""

    async def gate(self, job: Job) -> None:
        while self.held(job.side):
            await self.bell.wait()

    async def turn(self, job: Job, places: asyncio.Semaphore | None = None) -> None:
        """Between two pieces: wait while this transfer is paused. Meanwhile others may use its place for a piece."""
        lent = False
        try:
            while job.state in ("paused", "waiting") or self.held(job.side):
                if places and not lent and job.state != "running":
                    places.release()
                    lent = True
                await self.bell.wait()
        finally:
            if lent:
                await places.acquire()

    async def on_pause(self, id: str = "") -> None:
        """One transfer, or all of them."""
        if not id:
            self.save_settings(paused=True)
        for j in self.jobs:
            if j.id == id and j.state in ("waiting", "running"):
                j.state = "paused"
        self.save_jobs()
        self.ring()

    async def on_continue(self, id: str = "") -> None:
        if not id:
            self.save_settings(paused=False)
            self.overtime = False
            self.try_now()
        for j in self.jobs:
            if j.state == "paused" and id in ("", j.id):
                j.state, j.again = "waiting", 0
        self.save_jobs()
        self.ring()

    # ---------------------------------------------------------------- the queue
    async def on_pick(self, path: str) -> None:
        self.need("ready")
        self.native.pick(path)          # Java answers with picked()

    def describe(self, uri: str) -> dict:
        try:
            return json.loads(str(self.native.describe(uri)))
        except Exception as e:
            log.warning("cannot read a chosen file: %r", e)
            return {}

    def picked(self, uris: list[str], folder: str, keep: bool, found: list[dict] | None = None) -> None:
        jobs = []
        for uri, d in zip(uris, found or map(self.describe, uris)):
            name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", d.get("name") or name_in(uri)).strip().rstrip(".") or "File"
            jobs.append(Job("up", name, folder, uri, d.get("size"), d.get("mtime"), keep))
        self.add(*jobs)

    async def on_fetch(self, path: str, kind: str = "down") -> None:
        await self.on_fetch_many([path], kind)

    async def on_fetch_many(self, paths: list, kind: str = "down") -> None:
        """kind: down (save to the phone, folders too) | open | share"""
        self.need("ready")
        if kind not in ("down", "open", "share") or not paths:
            raise Refused("Unknown action.")
        jobs: dict[str, Job] = {}
        for path in paths:
            node = self.vault.stat(path)
            if node is None:
                raise Refused("This file is no longer there. It may have been deleted on another device.")
            if not node.is_dir:
                jobs.setdefault(node.fid, Job(kind, node.name, node.path, size=node.size, fid=node.fid))
                continue
            if kind != "down":
                raise Refused("A folder cannot be shared. Save it to the phone, or choose the files in it.")
            above = str(PurePosixPath(node.path).parent)
            for row in self.index.list(node.path + "/"):
                p = PurePosixPath(row["path"])
                if p.name != DIR_MARK:
                    jobs[row["fid"]] = Job("down", p.name, row["path"], size=row["size"], fid=row["fid"],
                                           sub=str(p.parent.relative_to(above)))
        if not jobs:
            raise Refused("This folder is empty.")
        total = sum(j.size for j in jobs.values())
        self.room_for(total)
        if kind == "share" and len(jobs) > 1:
            self.add(Job("share", f"{len(jobs)} files", "", size=total, fids=list(jobs)))
        else:
            self.add(*jobs.values())

    def room_for(self, size: int) -> None:
        if shutil.disk_usage(self.home).free < size + SPARE_ROOM:
            raise Refused("There is not enough free space on this phone.")

    async def on_cancel(self, id: str) -> None:
        self.drop([j for j in self.jobs if j.id == id and j.state != "done"])

    async def on_cancel_all(self) -> None:
        self.drop([j for j in self.jobs if j.state in ACTIVE])

    def drop(self, jobs: list[Job]) -> None:
        gone = {j.id for j in jobs}
        self.jobs = [j for j in self.jobs if j.id not in gone]
        for j in jobs:
            self.stop(j)
        self.release(jobs)
        self.save_jobs()
        self.ring()

    def stop(self, job: Job) -> None:
        job.state = "failed"
        if task := self.running.pop(job.id, None):      # only once: the upload tidies up after itself
            task.cancel()

    async def on_retry(self, id: str = "") -> None:
        """One failed transfer, or all of them."""
        for j in self.jobs:
            if id in ("", j.id) and (j.state == "failed" or j.state == "waiting" and j.again):
                j.state, j.error, j.again, j.tries, j.done = "waiting", "", 0, 0, 0
        self.save_jobs()
        self.ring()

    async def on_clear_jobs(self, state: str = "") -> None:
        """Forget what is finished. state: done | failed | empty for both"""
        gone = [j for j in self.jobs if j.state not in ACTIVE and state in ("", j.state)]
        self.jobs = [j for j in self.jobs if j not in gone]
        self.release(gone)
        self.save_jobs()

    def add(self, *jobs: Job) -> None:
        for j in jobs:
            j.id = uuid.uuid4().hex
        old = set([j for j in self.jobs if j.state == "done"][:-100])
        self.jobs = [*(j for j in self.jobs if j not in old), *jobs]
        self.save_jobs()
        self.ring()

    def folder_moved(self, src: str, to: str) -> None:
        """Files that wait to be uploaded into a folder follow it when it gets another name or place."""
        for j in self.jobs:
            if j.kind == "up" and (j.path + "/").startswith(src + "/"):
                j.path = to + j.path[len(src):]
        self.unsaved = True

    def release(self, jobs: list[Job]) -> None:
        """Android remembers only a few hundred files that an app may read again."""
        needed = {j.uri for j in self.jobs if j.state != "done"}
        for uri in {j.uri for j in jobs if j.keep} - needed:
            try:
                self.native.release(uri)
            except Exception as e:
                log.warning("release: %r", e)

    def ring(self) -> None:
        bell, self.bell = self.bell, asyncio.Event()
        bell.set()

    # ---------------------------------------------------------------- after a restart
    # uploads.json holds the queue. With thousands of files it is not written after each one: started.json holds the
    # few that began since then, so that a file which reached Telegram is not sent again under a second name.
    def load_jobs(self) -> list[Job]:
        self.started = {}
        try:
            saved = json.loads((self.home / "uploads.json").read_text())
            jobs = [Job(**{k: v for k, v in j.items() if k in SAVED}) for j in saved]
        except (OSError, ValueError, TypeError, AttributeError):
            return []
        try:
            started = json.loads((self.home / "started.json").read_text())
        except (OSError, ValueError):
            started = {}
        for j in jobs:
            j.target, j.begun = started.get(j.id, (j.target, j.begun))
            if j.kind == "up" and not j.keep and j.state in ACTIVE:
                j.state, j.error = "failed", "Golder was closed before this file was uploaded. Share it again."
            if j.out:
                try:
                    self.native.finishDownload(j.out, False)
                except Exception as e:              # the user may have deleted it
                    log.warning("unfinished download: %r", e)
                j.out = ""
        return jobs

    def save_jobs(self) -> None:
        keep = [{k: getattr(j, k) for k in SAVED} | {"state": "waiting" if j.state == "running" else j.state}
                for j in self.jobs if j.side != "now" and j.state != "done"]
        self.write_file("uploads.json", keep)
        self.unsaved, self.saved_at, self.started = False, time.time(), {}
        (self.home / "started.json").unlink(missing_ok=True)

    def write_file(self, name: str, data) -> None:
        part = self.home / (name + ".part")
        part.write_text(json.dumps(data))
        os.replace(part, self.home / name)

    async def waiting(self) -> int:
        return sum(j.state in ACTIVE and j.kind == "up" for j in self.jobs) if self.vault else 0

    # ---------------------------------------------------------------- the engine
    async def pump(self) -> None:
        """Starts what can start. Looks once a second while something is going on."""
        while True:
            bell = self.bell
            try:
                self.start_jobs()
                self.show_progress()
                if self.unsaved and (len(self.jobs) < SHOWN or time.time() - self.saved_at > 5):
                    self.save_jobs()
                self.tidy()
            except Exception:                       # one bad moment must not stop all transfers for good
                log.exception("pump")
            idle = not self.said and not self.unsaved and not any(j.state in ACTIVE for j in self.jobs)
            try:
                await asyncio.wait_for(bell.wait(), 60 if idle else 1)
            except TimeoutError:
                pass

    def start_jobs(self) -> None:
        """One upload, one download and one file to open at a time; each already moves several pieces at once."""
        if self.vault is None:
            return
        now = time.time()
        if self.settings.get("paused") and not any(j.state in ACTIVE and j.side != "now" for j in self.jobs):
            self.save_settings(paused=False)        # nothing left that was paused: the next file starts by itself
        for j in self.jobs:
            if j.state == "running":
                self.measure(j, now)
        for side in ("up", "down", "now"):
            if self.held(side) or any(j.state == "running" and j.side == side for j in self.jobs):
                continue
            job = next((j for j in self.jobs if j.state == "waiting" and j.side == side and j.again <= now
                        and not (j.target and self.syncing)), None)     # it may be there already, see already()
            if job is None:
                continue
            if job.id in self.running:              # it was paused and goes on where it stopped
                job.state, job.moved = "running", now
                self.ring()
            elif side != "up" or not self.paused_until():
                job.state = "running"
                job.begin()
                self.running[job.id] = asyncio.create_task(self.work_on(job))

    def measure(self, job: Job, now: float) -> None:
        if self.held(job.side):
            job.marks.clear()
            job.moved = now
        elif not job.marks or now - job.marks[-1][0] >= 0.9:
            done = min(sum(job.parts.values()), 2**60 if job.size is None else job.size)
            if done != job.done:
                job.done, job.moved = done, now
            job.marks.append((now, done))

    async def work_on(self, job: Job) -> None:
        JOB.set(job)
        me = asyncio.current_task()
        try:
            await (self.upload(job) if job.kind == "up" else self.fetch(job))
            job.state, job.done = "done", job.size or job.done
            if job.side != "now":
                self.batch[job.kind] += 1
        except Exception as e:
            if self.running.get(job.id) is me:      # otherwise it was cancelled a moment ago
                self.failed(job, e)
        finally:
            if self.running.get(job.id) is me:
                del self.running[job.id]
            self.unsaved = True
            self.ring()

    def failed(self, job: Job, e: Exception) -> None:
        log.warning("%s %s failed: %r", job.kind, job.name, e)
        job.error, again = self.why_failed(e)
        job.done = 0
        if again and job.side != "now" and job.tries < len(PAUSES):
            job.again = 0 if isinstance(e, NameTaken) else time.time() + max(PAUSES[job.tries], getattr(e, "seconds", 0))
            job.tries += 1
            job.state = "waiting"
            return
        job.state = "failed"
        if job.side != "now":
            self.batch["failed"] += 1

    @staticmethod
    def why_failed(e: Exception) -> tuple[str, bool]:
        """A text for the user, and whether it makes sense to try again without asking."""
        if isinstance(e, (VaultError, Refused)):
            return str(e), False
        if isinstance(e, NameTaken):
            return "", True
        if isinstance(e, errors.FloodError):
            return "Telegram asks for a pause", True
        if isinstance(e, errors.UnauthorizedError):
            return "Telegram ended this login. Log out in Golder, then log in again.", False
        if isinstance(e, OSError) and e.errno == 28:
            return "The phone's storage is full", False
        if isinstance(e, (OSError, EOFError, errors.ServerError, errors.FilePartMissingError)):
            return "No connection to Telegram", True
        return f"Something went wrong ({type(e).__name__})", False

    # ---------------------------------------------------------------- uploads
    def already(self, job: Job) -> bool:
        """It reached Telegram, but Android stopped the app before that was written down."""
        row = self.index.latest(job.target) if job.target else None
        return bool(row) and row["ts"] >= int(job.begun) and job.size in (None, row["size"])

    async def upload(self, job: Job) -> None:
        if self.already(job):
            return
        try:
            fd = await asyncio.to_thread(self.native.openRead, job.uri)
        except Exception as e:
            log.warning("cannot open %s: %r", job.name, e)
            raise Refused("Golder cannot read this file any more. Choose it again.") from None
        with os.fdopen(int(fd), "rb", buffering=0) as f:
            def fill(n: int) -> bytes:
                buf = bytearray()
                try:
                    while len(buf) < n and (part := f.read(min(n - len(buf), 2**20))):
                        buf += part
                except OSError as e:
                    raise Refused(f"This file could not be read from the phone ({e.strerror}).") from None
                return bytes(buf)

            async def read(n: int) -> bytes:
                await self.turn(job, self.vault.up_slots)
                return await asyncio.to_thread(fill, n)
            folder = self.vault.stat(job.path)
            path = self.spare(job.path if folder and folder.is_dir else "/", job.name)
            job.target, job.begun = path, time.time()
            self.started[job.id] = path, job.begun
            self.write_file("started.json", self.started)
            try:                                    # some apps report a wrong size, so the end of the file decides
                node = await self.vault.write(path, read, None, job.mtime)
            except NameTaken:
                self.vault._spawn(self.vault._discard(list(job.sent)))
                raise
        self.sent.append([time.time(), node.size])
        self.write_file("sent.json", self.sent)
        job.size, job.fid, job.state = node.size, node.fid, "done"      # the next one can start while the picture is made
        self.unsaved = True
        self.ring()
        try:
            await self.uploaded(job.uri, node)
        except Exception as e:                      # the file is stored, only its picture is missing
            log.warning("no thumbnail for %s: %r", job.name, e)
        self.release([job])

    # ---------------------------------------------------------------- downloads
    def job_row(self, job: Job, fid: str):
        row = self.index.db.execute("SELECT * FROM files WHERE fid = ? AND status = 'complete'", (fid,)).fetchone() \
            if fid else self.index.latest(job.path)
        if row is None:
            raise Refused("This file is no longer there. It may have been deleted on another device.")
        return row

    async def fetch(self, job: Job) -> None:
        if job.kind == "down":
            return await self.save(job)
        rows = [self.job_row(job, fid) for fid in job.fids or [job.fid]]
        self.room_for(sum(r["size"] for r in rows))
        self.tidy(OPENED_FOR)
        folder, paths = self.out / (job.id if job.fids else rows[0]["fid"]), []
        for row in rows:
            name, n = short_name(PurePosixPath(row["path"]).name), 0
            target = folder / name
            while target in paths:
                n += 1
                target = folder / f"{n} {name}"
            paths.append(target)
            if target.exists():
                os.utime(folder)
                continue
            folder.mkdir(parents=True, exist_ok=True)
            part = folder.with_name("part")
            try:
                with part.open("wb", buffering=0) as to:
                    await self.copy_out(row, job, to)
                os.replace(part, target)
            finally:
                part.unlink(missing_ok=True)
        mimes = [mimetypes.guess_type(p.name)[0] or "application/octet-stream" for p in paths]
        if len(paths) > 1:
            self.native.shareMany(json.dumps([str(p) for p in paths]), common_type(mimes))
        else:
            (self.native.view if job.kind == "open" else self.native.share)(str(paths[0]), mimes[0])

    async def save(self, job: Job) -> None:
        row = self.job_row(job, job.fid)
        self.room_for(row["size"])
        mime = mimetypes.guess_type(job.name)[0] or "application/octet-stream"
        uri = job.out = str(await asyncio.to_thread(self.native.createDownload, job.name, mime, job.sub))
        ok = False
        try:
            self.save_jobs()                        # so the unfinished file can be deleted after a restart
            fd = await asyncio.to_thread(self.native.openWrite, uri)
            with os.fdopen(int(fd), "wb", buffering=0) as to:
                await self.copy_out(row, job, to)
            ok = True
        finally:                                    # an unfinished download never shows up in the phone's folders
            job.out = ""
            await asyncio.shield(asyncio.to_thread(self.native.finishDownload, uri, ok))

    async def copy_out(self, row, job: Job, out) -> None:
        def put(data: bytes) -> None:
            view = memoryview(data)
            while view:
                view = view[out.write(view):]
        before = written = sum(job.parts.values())
        async for data in self.vault._stream(row):      # checks every piece and the whole file
            await asyncio.to_thread(put, data)
            written += len(data)
            if sum(job.parts.values()) < written:       # this piece was still on the phone
                job.parts = {0: written}
            await self.turn(job)
        job.parts = {0: before + row["size"]}

    # ---------------------------------------------------------------- decrypted copies for other apps
    @property
    def out(self) -> Path:
        return self.opened / "out"

    def tidy(self, older: float = 3600) -> None:
        """Other apps read a shared file a moment later, so it stays for a while, but not for long."""
        if not self.out.is_dir():
            return
        busy = {j.id if j.fids else j.fid for j in self.jobs if j.side == "now" and j.state in ACTIVE}
        for d in self.out.iterdir():
            if d.is_dir() and d.name not in busy and d.stat().st_mtime < time.time() - older:
                shutil.rmtree(d, ignore_errors=True)

    def temp_size(self) -> int:
        if time.time() - self.temp_at > 5:
            self.temp_at = time.time()
            self.temp_bytes = sum(p.stat().st_size for p in self.out.rglob("*") if p.is_file()) if self.out.is_dir() else 0
            if hasattr(self, "view_temp"):
                self.temp_bytes += self.view_temp()
        return self.temp_bytes

    async def on_clear_temp(self) -> None:
        self.need("ready")
        self.tidy(-1)
        if hasattr(self, "view_clear_temp"):
            await self.view_clear_temp()
        self.temp_at = 0

    # ---------------------------------------------------------------- notification
    def show_progress(self) -> None:
        """Keeps Android from stopping the app while something is moving, and shows how far it is."""
        note = self.progress() if self.vault else None
        text = json.dumps(note) if note else ""
        if text != self.said:
            self.said = text
            try:
                self.native.busy(text)
            except Exception as e:
                log.warning("notification: %r", e)
        if not text and any(self.batch.values()):
            self.show_end()

    def progress(self) -> dict | None:
        """percent: -1 is unknown. paused: only a note, no service is needed. awake: keep the processor on.
        buttons: Pause or Continue, and Cancel."""
        limit = self.paused_until()             # a pause until tomorrow needs no service, then the phone may sleep
        busy = [j for j in self.jobs if j.state == "running" or j.state == "waiting" and not (limit and j.kind == "up")]
        note = {"title": "", "text": "", "percent": -1, "paused": False, "awake": True, "buttons": True}
        if not busy:
            work = self.files_busy() if hasattr(self, "files_busy") else ""
            return note | {"title": work, "buttons": False} if work else None
        moving = [j for j in busy if j.state == "running"]
        now = next((j for j in moving if not self.held(j.side)), (moving or busy)[0])
        if why := self.held(now.side):
            title = {"paused": "Transfers are paused", "wifi": "Waiting for Wi-Fi", "offline": "Waiting for the internet",
                     "overtime": "Open Golder to continue"}[why]
            text = f"{files(len(busy))} left"
            if why == "overtime":
                text += ". Android pauses long transfers after six hours."
            return note | {"title": title, "text": text, "paused": why in ("paused", "overtime"), "awake": False}
        if now.again > time.time():
            return note | {"title": "Waiting to try again", "text": f"{now.name}: {now.error}", "awake": False}
        verb = {"up": "Uploading", "down": "Saving", "open": "Opening", "share": "Preparing"}[now.kind]
        text = [f"{amount(now.done)} of {amount(now.size)}"] if now.size else []
        if len(busy) > 1:
            text.append(f"{len(busy) - 1} more")
        return note | {"title": f"{verb} {now.name}", "text": ", ".join(text),
                       "percent": min(100, 100 * now.done // now.size) if now.size else -1}

    def show_end(self) -> None:
        """One short message when everything is finished."""
        up, down, bad = self.batch["up"], self.batch["down"], self.batch["failed"]
        self.batch = dict.fromkeys(self.batch, 0)
        title = ", ".join(files(n) + word for n, word in ((up, " uploaded"), (down, " saved"), (bad, " failed")) if n)
        text, until = "", self.paused_until()
        if until and (left := sum(j.state == "waiting" and j.kind == "up" for j in self.jobs)):
            when = time.strftime("%a %H:%M", time.localtime(until))
            text = f"Daily upload limit reached. {files(left)} left. Open Golder after {when} to continue."
        if title or text:
            try:
                self.native.ended(title or "Uploads are waiting", text)
            except Exception as e:
                log.warning("notification: %r", e)

    def button(self, name: str) -> None:
        """Pressed in the notification."""
        if name == "pause":
            self.save_settings(paused=True)
        elif name == "continue":
            self.save_settings(paused=False)
            self.overtime = False
        elif name == "cancel":                      # not forgotten: Retry brings them back
            for j in self.jobs:
                if j.state in ACTIVE:
                    self.stop(j)
                    j.error = "Cancelled"
            self.save_jobs()
        self.ring()

    def timed_out(self) -> None:
        """Android lets an app transfer for six hours a day while it is not open."""
        log.warning("Android ended the transfer service after its time limit")
        self.overtime = True
        self.ring()

    def opened_again(self) -> None:
        """The app is on the screen: the six hours start again."""
        self.overtime = False
        self.try_now()
        self.ring()


def files(n: int) -> str:
    return f"{n} {'file' if n == 1 else 'files'}"


def name_in(uri: str) -> str:
    """For a file that Android tells nothing about: many addresses end with the name, others with a number."""
    name = unquote(uri).rpartition("/")[2]
    return name if re.fullmatch(r".*\w.*\.\w{1,8}", name) else "File"


def short_name(name: str) -> str:
    """Android allows 255 bytes, which are only 85 Hindi letters."""
    stem, dot, ext = name.rpartition(".")
    if not stem or len(ext.encode()) > 20:
        stem, dot, ext = name, "", ""
    return stem.encode()[:240 - len((dot + ext).encode())].decode(errors="ignore") + dot + ext


def common_type(mimes: list[str]) -> str:
    """image/jpeg and image/png: image/*"""
    if len(set(mimes)) == 1:
        return mimes[0]
    first = {m.split("/")[0] for m in mimes}
    return f"{first.pop()}/*" if len(first) == 1 else "*/*"


def amount(n: float) -> str:
    """The same as size() in app.js."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" and n < 100 else f"{round(n)} {unit}"
        n /= 1024
    return ""
