"""The Android app: the same login and vault as on the computer, with a file browser instead of a drive.

Java starts this with start(), shows `url` in a WebView and hands over picked files with picked(). Files are
read and written through file descriptors, so nothing is copied to the phone's storage on the way up.
"""
from __future__ import annotations

import asyncio
import gc
import json
import logging
import re
import shutil
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aiohttp import web

from . import NAME, android
from .app import SECURE, UI, App, Refused
from .config import Config
from .demo import NOTE, WELCOME, DemoSession
from .phone_files import Files
from .phone_jobs import ACTIVE, Held, Jobs
from .phone_view import View
from .session import TelegramSession

log = logging.getLogger("tgvault")

# The page may also show pictures and play videos that this app serves.
PAGE = SECURE | {"Content-Security-Policy": SECURE["Content-Security-Policy"].replace(
    "img-src 'self' data:", "img-src 'self' data: blob:; media-src 'self'")}

REPO = "https://github.com/Gauravtiwari31/golder"
FOR_PC = f"""Golder for your computer
Windows: {REPO}/releases/latest/download/Golder.exe
Mac: {REPO}/blob/main/SETUP.md#2b-install-on-macos"""

COLOR = re.compile("#[0-9a-fA-F]{6}")
NAME_OF_LOOK = re.compile("[a-z]{1,20}")


class PhoneApp(Files, Jobs, View, App):
    chunk_mib = 16              # phones have less memory than computers
    workers = 2

    def __init__(self, home: Path, cache: Path, native, session_class=TelegramSession):
        super().__init__(home, session_class)
        self.native, self.opened = native, cache / "open"
        self.real_home, self.demo_home = home, home / "demo"
        self.settings["automount"] = False
        self.jobs_init()
        shutil.rmtree(self.opened, ignore_errors=True)      # decrypted copies from last time

    async def serve(self) -> None:
        await super().serve()
        self.pumps = [asyncio.create_task(self.pump())]
        self.tell_theme()
        try:
            self.native.watch()             # Java answers with network()
        except Exception as e:
            log.warning("network state: %r", e)

    async def shutdown(self) -> None:
        for t in [*self.pumps, *self.running.values()]:
            t.cancel()
        await super().shutdown()

    # ---------------------------------------------------------------- page
    PARTS = "shell", "files", "view", "jobs"            # ui/phone/<part>.html
    ORDER = "theme", "motion", "shell", "filelist", "files", "filepick", "filephotos", "view"   # then the rest, jobs last
    UI_FILES = App.UI_FILES + r"|phone/(?:[a-z_]+\.(?:css|js|opus)|icons\.svg)|view/.+"

    @classmethod
    def ui_files(cls, kind: str) -> list[str]:
        """The page's scripts or styles in the order they are loaded. A part loads files like view_docs.js itself."""
        there = {p.stem for p in (UI / "phone").glob("*." + kind) if "_" not in p.stem}
        return [n for n in (*cls.ORDER, *sorted(there.difference(cls.ORDER, ["jobs"])), "jobs") if n in there]

    async def get_file(self, request: web.Request) -> web.StreamResponse:
        file = request.match_info["file"]
        if file.startswith("view/"):
            self.need_unlocked()
            return await self.get_view(request, file[5:])
        if file:
            return await super().get_file(request)
        html = (UI / "index.html").read_text(encoding="utf-8")
        prefs = self.settings.get("prefs", {})      # the right colours from the first picture on
        look = "".join(f' data-{k}="{v}"' for k in ("theme", "look") if NAME_OF_LOOK.fullmatch(v := str(prefs.get(k, ""))))
        look += " data-black" * (prefs.get("black") is True)
        html = html.replace('<html lang="en">', f'<html lang="en"{look}>')
        css = "".join(f'<link rel="stylesheet" href="phone/{p}.css">' for p in self.ui_files("css"))
        js = "".join(f'<script src="phone/{p}.js"></script>' for p in self.ui_files("js"))
        parts = "".join((UI / "phone" / f"{p}.html").read_text(encoding="utf-8") for p in self.PARTS)
        for a, b in (('<link rel="stylesheet" href="app.css">', '<link rel="stylesheet" href="app.css">' + css),
                     ("</main>", "</main>" + parts),
                     ('<script src="app.js"></script>', '<script src="app.js"></script>' + js),
                     ("<li>Drive</li>", "<li>Files</li>"), ("this computer", "this phone")):
            assert a in html, a
            html = html.replace(a, b)
        return web.Response(text=html, content_type="text/html", headers=PAGE)

    # ---------------------------------------------------------------- the app lock, see Lock.java
    def need_unlocked(self) -> None:
        """The cover is drawn by Java. This makes sure that the page behind it learns nothing either."""
        if self.native.locked():
            raise web.HTTPForbidden(text="locked")

    async def get_state(self, request: web.Request) -> web.Response:
        self.need_unlocked()
        return await super().get_state(request)

    async def action(self, request: web.Request) -> web.Response:
        self.need_unlocked()
        return await super().action(request)

    async def on_lock(self, after: int) -> None:
        """Seconds that the app may be away before it locks, -1: no lock. Java asks for the fingerprint first."""
        if after not in (-1, 0, 60, 300):
            raise Refused("Unknown time.")
        if not self.native.canLock():
            raise Refused("This phone has no screen lock. Set a PIN, pattern or password in Android's settings first.")
        self.native.lock(after)

    async def on_hide(self, on: bool) -> None:
        self.native.hide(bool(on))

    # ---------------------------------------------------------------- other places
    async def on_pc_share(self) -> None:
        self.native.shareText(FOR_PC)

    async def on_pc_open(self) -> None:
        self.native.browse(REPO + "#quick-start")

    async def on_game(self) -> None:
        self.native.game()

    def state(self) -> dict:
        s = super().state() | {"phone": True, "prefs": self.settings.get("prefs", {}), "net": self.net, "demo": self.demo,
                               "lock": self.native.lockAfter(), "hide": self.native.hidden(),
                               "demoOffer": self.stage == "setup" and not self.cfg}
        if self.stage == "ready":
            s |= self.files_state() | self.jobs_state() | self.view_state()
        return s

    async def on_pref(self, name: str, value) -> None:
        """Small choices of the page, such as the sort order. localStorage would be lost: the port changes every time."""
        prefs = self.settings.get("prefs", {}) | {name: value}
        if len(json.dumps(prefs)) > 20_000:
            raise Refused("Too many settings.")
        self.save_settings(prefs=prefs)
        if name == "theme":
            self.tell_theme()

    def tell_theme(self) -> None:
        theme = self.settings.get("prefs", {}).get("theme")
        self.native.theme(theme if theme in ("light", "dark") else "system")

    async def on_look(self, light: dict, dark: dict, look: str = "", black: bool = False, opening: bool = True) -> None:
        """The colours the page has now, for everything that Android draws before the page is there."""
        for colors in (light, dark):
            if not isinstance(colors, dict) or len(colors) > 20 or not all(
                    NAME_OF_LOOK.fullmatch(k) and COLOR.fullmatch(str(v)) for k, v in colors.items()):
                raise Refused("These are not colours.")
        if look and not NAME_OF_LOOK.fullmatch(look):
            raise Refused("Unknown look.")
        self.native.look(json.dumps({"look": look, "black": bool(black), "opening": bool(opening), "light": light, "dark": dark}))

    async def on_back(self, on: bool) -> None:
        """Whether the page has something to go back to. If not, Android's own way out of the app is used."""
        self.native.back(bool(on))

    def unlocked(self, key: bytes) -> None:
        self.store = Held(self.store, self)
        super().unlocked(key)
        self.vault.cache_chunks = 2
        self.ring()

    # ---------------------------------------------------------------- demo
    @property
    def demo(self) -> bool:
        return isinstance(self.tg, DemoSession)

    async def on_demo(self) -> None:
        """Everything the demo writes goes to its own folder, so none of it can reach a real account."""
        self.need("setup")
        if self.cfg:
            raise Refused("The demo is only for phones without an account in Golder.")
        shutil.rmtree(self.demo_home, ignore_errors=True)
        self.demo_home.mkdir(parents=True)
        self.enter_demo()

    def begin(self) -> None:
        super().begin()
        if self.stage == "setup" and not self.cfg and any((self.demo_home / "pieces").glob("*.json")):
            self.enter_demo()               # Android stopped the app in the middle of the demo

    def enter_demo(self) -> None:
        self.before_demo = dict(self.settings), self.sent, self.jobs
        self.home, self.sent, self.notice = self.demo_home, [], NOTE
        self.jobs = self.load_jobs()
        self.cfg = Config(0, "", NAME, self.chunk_mib, self.workers)
        self.tg = DemoSession(self.home / "pieces")
        self.stage = "opening"
        self.background(self.open_vault())

    async def on_passphrase(self, passphrase: str, repeat: str = "", remember: bool = False) -> None:
        await super().on_passphrase(passphrase, repeat, remember)
        if self.demo:
            self.notice = NOTE
            rest = [WELCOME.encode()]

            async def read(_n: int) -> bytes:
                return rest.pop() if rest else b""
            await self.vault.write("/Welcome.txt", read)

    async def on_logout(self) -> None:
        if self.stage == "ready":           # without the vault nobody could see or cancel them
            if any(j.state in ACTIVE for j in self.jobs):
                raise Refused("Files are still being transferred. Wait for them or cancel them, then log out.")
            if work := self.files_busy():
                raise Refused(f"{work}. Wait until this is done, then log out.")
        demo = self.demo
        await super().on_logout()
        await self.files_logout()
        await self.view_logout()
        for task in self.running.values():      # only pictures of files that are stored already
            task.cancel()
        self.release(self.jobs)
        self.jobs = []
        if demo:
            shutil.rmtree(self.demo_home, ignore_errors=True)
            self.home, self.cfg, self.notice = self.real_home, None, ""
            self.settings, self.sent, self.jobs = self.before_demo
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
        gc.freeze()                 # Java turned it off while the modules were loaded: a quarter faster, and later
        gc.enable()                 # it does not look through all of them again and again
        return _app.url


def picked(uris: str, folder: str, keep: bool) -> None:
    """uris: one per line. Asking Android about hundreds of files takes a while, so it is done on Java's thread."""
    every = uris.split("\n")
    for i in range(0, len(every), 50):
        some = every[i:i + 50]
        _loop.call_soon_threadsafe(_app.picked, some, folder, bool(keep), [_app.describe(u) for u in some])


def tell(what: str, *args) -> None:
    """network, button, timed_out, opened_again: see phone_jobs.py. Java does not wait for it."""
    if _app:
        _loop.call_soon_threadsafe(getattr(_app, what), *args)
