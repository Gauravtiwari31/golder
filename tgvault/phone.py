"""The Android app: the same login and vault as on the computer, with a file browser instead of a drive.

Java starts this with start(), shows `url` in a WebView and hands over picked files with picked(). Files are
read and written through file descriptors, so nothing is copied to the phone's storage on the way up.
"""
from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path, PurePosixPath

from aiohttp import web

from . import android
from .app import SECURE, UI, App, Refused
from .drive import DIR_MARK
from .session import TelegramSession
from .vault import VaultError, norm

log = logging.getLogger("tgvault")
DAY = 24 * 3600
GB = 2**30


@dataclass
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
    state: str = "waiting"      # waiting | running | done | failed
    error: str = ""


class PhoneApp(App):
    chunk_mib = 16              # phones have less memory than computers
    workers = 2

    def __init__(self, home: Path, cache: Path, native, session_class=TelegramSession):
        super().__init__(home, session_class)
        self.native, self.opened = native, cache / "open"
        self.settings["automount"] = False
        self.jobs: list[Job] = []
        self.running: dict[str, asyncio.Task] = {}
        self.wake = {"up": asyncio.Event(), "down": asyncio.Event()}
        self.pumps: list[asyncio.Task] = []
        self.said = ""
        try:                        # [time, bytes] of the last day's uploads
            self.sent = json.loads((home / "sent.json").read_text())
        except (OSError, ValueError):
            self.sent = []
        shutil.rmtree(self.opened, ignore_errors=True)      # decrypted copies from last time
        try:
            self.jobs = [Job(**j) for j in json.loads((home / "uploads.json").read_text())]
        except (OSError, ValueError, TypeError):
            pass

    async def serve(self) -> None:
        await super().serve()
        self.pumps = [asyncio.create_task(self.pump("up")), asyncio.create_task(self.pump("down")),
                      asyncio.create_task(self.notify())]

    async def shutdown(self) -> None:
        for t in [*self.pumps, *self.running.values()]:
            t.cancel()
        await super().shutdown()

    # ---------------------------------------------------------------- page
    UI_FILES = App.UI_FILES + r"|phone\.css|phone\.js"

    async def get_file(self, request: web.Request) -> web.StreamResponse:
        if request.match_info["file"]:
            return await super().get_file(request)
        html = (UI / "index.html").read_text(encoding="utf-8")
        for a, b in (('<link rel="stylesheet" href="app.css">',
                      '<link rel="stylesheet" href="app.css"><link rel="stylesheet" href="phone.css">'),
                     ("</main>", "</main>" + (UI / "phone.html").read_text(encoding="utf-8")),
                     ('<script src="app.js"></script>', '<script src="app.js"></script><script src="phone.js"></script>'),
                     ("<li>Drive</li>", "<li>Files</li>"), ("this computer", "this phone")):
            assert a in html, a
            html = html.replace(a, b)
        return web.Response(text=html, content_type="text/html", headers=SECURE)

    def state(self) -> dict:
        s = super().state() | {"phone": True}
        if self.stage == "ready":
            row = self.index.db.execute("SELECT COUNT(*), MAX(commit_msg) FROM files").fetchone()
            s |= {"limit": self.limit, "sentToday": sum(x[1] for x in self.sent if x[0] > time.time() - DAY),
                  "pausedUntil": self.paused_until(), "rev": f"{row[0]}-{row[1]}-{len(self.vault.blanks)}",
                  "jobs": [{k: v for k, v in asdict(j).items() if k in
                            ("id", "kind", "name", "size", "done", "state", "error")} for j in reversed(self.jobs)]}
        return s

    def unlocked(self, key: bytes) -> None:
        super().unlocked(key)
        self.vault.cache_chunks = 2
        self.ring()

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

    # ---------------------------------------------------------------- browsing
    @staticmethod
    def entry(n) -> dict:
        return {"name": n.name, "path": n.path, "dir": n.is_dir, "size": n.size, "time": n.mtime}

    async def on_list(self, path: str) -> dict:
        self.need("ready")
        node = self.vault.stat(path)
        while node is None or not node.is_dir:          # deleted on another device: show what is left
            path = str(PurePosixPath(norm(path)).parent)
            node = self.vault.stat(path)
        items = [self.entry(n) for n in self.vault.children(path)]
        return {"path": node.path, "items": sorted(items, key=lambda e: (not e["dir"], e["name"].casefold()))}

    async def on_search(self, text: str) -> dict:
        self.need("ready")
        text, found = text.casefold(), {}
        for row in self.index.list("/"):
            p = PurePosixPath(row["path"])
            if text in p.name.casefold() and p.name != DIR_MARK:
                found[row["path"]] = self.entry(self.vault.stat(row["path"]))
            for up in p.parents:
                if text in up.name.casefold() and up.name:
                    found[str(up)] = {"name": up.name, "path": str(up), "dir": True, "size": 0, "time": 0}
        return {"items": sorted(found.values(), key=lambda e: (not e["dir"], e["name"].casefold()))[:300]}

    @staticmethod
    def good_name(name: str) -> str:
        name = name.strip()
        if not name or name in (".", "..") or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or name.endswith("."):
            raise Refused('A name cannot be empty, end with a dot or contain \\ / : * ? " < > |')    # Windows would fail
        return name

    async def on_mkdir(self, path: str, name: str) -> None:
        self.need("ready")
        await self.vault.mkdir(f"{path}/{self.good_name(name)}")

    async def on_rename(self, path: str, name: str) -> None:
        self.need("ready")
        target = norm(f"{PurePosixPath(path).parent}/{self.good_name(name)}")
        if self.vault.stat(target) and target != norm(path):
            raise Refused(f"{name} already exists here.")
        await self.vault.rename(path, target)

    async def on_remove(self, path: str) -> None:
        self.need("ready")
        await self.vault.remove(path)

    # ---------------------------------------------------------------- transfers
    async def on_pick(self, path: str) -> None:
        self.need("ready")
        self.native.pick(path)          # Java answers with picked()

    def picked(self, uris: list[str], folder: str, keep: bool) -> None:
        for uri in uris:
            try:
                d = json.loads(str(self.native.describe(uri)))
            except Exception as e:
                log.warning("cannot read a chosen file: %r", e)
                d = {"name": "File"}
            name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", d.get("name") or "File").strip().rstrip(".") or "File"
            self.add(Job("up", name, folder, uri, d.get("size"), d.get("mtime"), keep))

    async def on_fetch(self, path: str, kind: str = "down") -> None:
        self.need("ready")
        if kind not in ("down", "open", "share"):
            raise Refused("Unknown action.")
        node = self.vault.stat(path)
        if node is None:
            raise Refused("This file is no longer there. It may have been deleted on another device.")
        if not node.is_dir:
            self.add(Job(kind, node.name, node.path, size=node.size))
            return
        above = str(PurePosixPath(node.path).parent)
        for row in self.index.list(node.path + "/"):
            p = PurePosixPath(row["path"])
            if p.name != DIR_MARK:
                self.add(Job("down", p.name, row["path"], size=row["size"], sub=str(p.parent.relative_to(above))))

    async def on_cancel(self, id: str) -> None:
        self.jobs = [j for j in self.jobs if j.id != id or j.state == "running"]
        if task := self.running.get(id):
            task.cancel()
        self.save_jobs()

    async def on_retry(self, id: str) -> None:
        for j in self.jobs:
            if j.id == id and j.state == "failed":
                j.state, j.error, j.done = "waiting", "", 0
        self.save_jobs()
        self.ring()

    async def on_clear_jobs(self) -> None:
        self.jobs = [j for j in self.jobs if j.state in ("waiting", "running")]
        self.save_jobs()

    def add(self, job: Job) -> None:
        job.id = uuid.uuid4().hex
        self.jobs = [j for j in self.jobs if j.state != "done"][-500:] + [job]
        self.save_jobs()
        self.ring()

    def ring(self) -> None:
        for e in self.wake.values():
            e.set()

    def save_jobs(self) -> None:
        keep = [asdict(j) | {"done": 0, "state": "failed" if j.state == "failed" else "waiting"}
                for j in self.jobs if j.kind == "up" and j.keep and j.state != "done"]
        part = self.home / "uploads.part"
        part.write_text(json.dumps(keep))
        os.replace(part, self.home / "uploads.json")

    async def waiting(self) -> int:
        return sum(j.state in ("waiting", "running") and j.kind == "up" for j in self.jobs)

    async def pump(self, side: str) -> None:
        """One upload and one download at a time; each already uses several connections' worth of pieces."""
        while True:
            job = next((j for j in self.jobs if j.state == "waiting" and (j.kind == "up") == (side == "up")), None)
            until = self.paused_until() if side == "up" else None
            if job is None or self.vault is None or until:
                self.wake[side].clear()
                try:
                    await asyncio.wait_for(self.wake[side].wait(), max(1, until - time.time()) if until else None)
                except TimeoutError:
                    pass
                continue
            job.state = "running"
            task = self.running[job.id] = asyncio.create_task(self.upload(job) if side == "up" else self.fetch(job))
            try:
                await asyncio.wait([task])
            except asyncio.CancelledError:
                task.cancel()
                raise
            del self.running[job.id]
            if task.cancelled():
                self.jobs = [j for j in self.jobs if j is not job]
            elif e := task.exception():
                log.warning("%s %s failed: %r", job.kind, job.name, e)
                job.state = "failed"
                job.error = str(e) if isinstance(e, (VaultError, Refused)) else \
                    "No connection to Telegram" if isinstance(e, ConnectionError) else \
                    "The phone's storage is full" if isinstance(e, OSError) and e.errno == 28 else \
                    "The file is no longer on this phone" if job.kind == "up" and (isinstance(e, FileNotFoundError) or not isinstance(e, OSError)) else \
                    f"Something went wrong ({type(e).__name__})"
            else:
                job.state, job.done = "done", job.size or job.done
            self.save_jobs()

    def free_path(self, folder: str, name: str) -> str:
        """Never replace a file silently: photo.jpg, photo (1).jpg, ..."""
        p, n = PurePosixPath(name), 0
        while self.vault.stat(path := norm(f"{folder}/{name}")):
            n += 1
            name = f"{p.stem} ({n}){p.suffix}"
        return path

    async def upload(self, job: Job) -> None:
        fd = await asyncio.to_thread(self.native.openRead, job.uri)
        with os.fdopen(int(fd), "rb", buffering=0) as f:
            def fill(n: int) -> bytes:
                buf = bytearray()
                while len(buf) < n and (part := f.read(min(n - len(buf), 2**20))):
                    buf += part
                return bytes(buf)

            async def read(n: int) -> bytes:
                return await asyncio.to_thread(fill, n)
            folder = job.path if self.vault.stat(job.path) else "/"
            path = self.free_path(folder, job.name)

            async def watch():
                while True:
                    await asyncio.sleep(0.3)
                    job.done = next((t.done for t in reversed(self.vault.transfers) if t.path == path), 0)
            watcher = asyncio.create_task(watch())
            try:                            # some apps report a wrong size, so the end of the file decides
                node = await self.vault.write(path, read, None, job.mtime)
                self.sent.append([time.time(), node.size])
                (self.home / "sent.json").write_text(json.dumps(self.sent))
            finally:
                watcher.cancel()

    async def fetch(self, job: Job) -> None:
        row = self.index.latest(job.path)
        if row is None:
            raise Refused("This file is no longer there.")
        mime = mimetypes.guess_type(job.name)[0] or "application/octet-stream"
        if job.kind == "down":
            uri = str(await asyncio.to_thread(self.native.createDownload, job.name, mime, job.sub))
            ok = False
            try:
                fd = await asyncio.to_thread(self.native.openWrite, uri)
                with os.fdopen(int(fd), "wb", buffering=0) as out:
                    await self.copy_out(row, job, out)
                ok = True
            finally:                        # an unfinished download never shows up in the phone's folders
                await asyncio.shield(asyncio.to_thread(self.native.finishDownload, uri, ok))
            return
        target = self.opened / row["fid"] / job.name
        if not target.exists():
            shutil.rmtree(self.opened, ignore_errors=True)
            target.parent.mkdir(parents=True)
            part = target.with_name("part")
            with part.open("wb", buffering=0) as out:
                await self.copy_out(row, job, out)
            os.replace(part, target)
        (self.native.view if job.kind == "open" else self.native.share)(str(target), mime)

    async def copy_out(self, row, job: Job, out) -> None:
        def put(data: bytes) -> None:
            view = memoryview(data)
            while view:
                view = view[out.write(view):]
        async for data in self.vault._stream(row):      # checks every piece and the whole file
            await asyncio.to_thread(put, data)
            job.done += len(data)

    async def notify(self) -> None:
        """Keep Android from stopping the app while something is moving, and show progress."""
        while True:
            paused = self.paused_until()        # then the phone may sleep
            busy = [j for j in self.jobs if j.state == "running" or j.state == "waiting" and not (paused and j.kind == "up")]
            busy = busy if self.vault else []
            text = ""
            if busy:
                now = next((j for j in busy if j.state == "running"), busy[0])
                done = f" {100 * now.done // now.size}%" if now.size else ""
                more = f", {len(busy) - 1} more" if len(busy) > 1 else ""
                text = f"{'Uploading' if now.kind == 'up' else 'Downloading'} {now.name}{done}{more}"
            if text != self.said:
                self.said = text
                try:
                    self.native.busy(text)
                except Exception as e:      # Android may refuse a service start from the background
                    log.warning("notification: %r", e)
            await asyncio.sleep(1)

    async def on_logout(self) -> None:
        if any(j.state in ("waiting", "running") for j in self.jobs):
            raise Refused("Files are still being transferred. Wait for them or cancel them, then log out.")
        await super().on_logout()
        self.jobs = []
        self.save_jobs()
        shutil.rmtree(self.opened, ignore_errors=True)


# -------------------------------------------------------------------- called from Java, on any thread
_app: PhoneApp | None = None
_loop: asyncio.AbstractEventLoop | None = None
_start_lock = threading.Lock()


def start(files_dir: str, cache_dir: str, native) -> str:
    """Starts once per process and returns the page's address."""
    global _app, _loop
    with _start_lock:
        if _app:
            return _app.url
        home = Path(files_dir) / "tgvault"
        home.mkdir(exist_ok=True)
        handler = RotatingFileHandler(home / "app.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
        logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
        logging.getLogger("telethon").setLevel(logging.WARNING)
        android.set_native(native)
        try:
            from golder_test import session_class       # only in the test build
        except ImportError:
            session_class = TelegramSession
        _loop = asyncio.new_event_loop()
        threading.Thread(target=_loop.run_forever, name="golder", daemon=True).start()

        async def make():
            app = PhoneApp(home, Path(cache_dir), native, session_class)
            await app.serve()
            return app
        _app = asyncio.run_coroutine_threadsafe(make(), _loop).result(60)
        return _app.url


def picked(uris: str, folder: str, keep: bool) -> None:
    """uris: one per line."""
    _loop.call_soon_threadsafe(_app.picked, uris.split("\n"), folder, bool(keep))
