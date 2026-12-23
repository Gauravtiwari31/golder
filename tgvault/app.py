"""The desktop app: setup -> login -> passphrase -> drive.

One asyncio loop runs Telegram, the WebDAV server and the window's small local API. The window is a
web page served from 127.0.0.1 behind a random token; `shell.py` shows it.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import secrets
from datetime import timedelta
from pathlib import Path

import segno
from aiohttp import web
from cryptography.exceptions import InvalidTag

from . import NAME, system
from .config import Config, load_config
from .crypto import WrongPassphrase, b64d, new_header, open_sealed, unlock
from .dav import DavServer
from .drive import DriveVault
from .index import Index
from .mount import MountError
from .session import BadKeys, LoginError, NeedPassword, TelegramSession
from .system import Mount
from .vault import VaultError, header_record, read_header

log = logging.getLogger("tgvault")
UI = Path(__file__).parent / "ui"
SECURE = {"Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                                     "img-src 'self' data:; connect-src 'self'; form-action 'none'; "
                                     "frame-ancestors 'none'; base-uri 'none'",
          "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}


class Refused(Exception):
    """A request the app cannot do now; the text is shown to the user."""


class App:
    UI_FILES = r"|app\.css|app\.js|icon\.png"
    chunk_mib = 32      # smaller than the CLI default: opening a file fetches whole chunks
    workers = 3

    def __init__(self, home: Path, session_class=TelegramSession):
        self.home, self.session_class = home, session_class
        self.ui_token, self.dav_token = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        self.stage = "connecting"   # setup | connecting | login | password | opening | passphrase | ready
        self.error = ""
        self.notice = ""
        self.account = ""
        self.qr_image = ""
        self.code_sent = False
        self.new_vault = False
        self.syncing = False
        self.mounting = False
        self.mount_error = ""
        self.installing = ""
        self.install_task: asyncio.Task | None = None
        self.problems: list[str] = []
        self.cfg: Config | None = None
        self.tg = None
        self.store = None
        self.index: Index | None = None
        self.header: dict | None = None
        self.vault: DriveVault | None = None
        self.mount: Mount | None = None
        self.port = 0
        self.lock = asyncio.Lock()              # one button press at a time
        self.task: asyncio.Task | None = None   # connect / QR wait in the background
        self.sync_task: asyncio.Task | None = None
        self.on_show = self.on_quit = lambda: None
        try:
            self.settings = json.loads((home / "app.json").read_text())
        except (OSError, ValueError):
            self.settings = {}

    # ---------------------------------------------------------------- server
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/ui/{self.ui_token}/"

    async def serve(self) -> None:
        dav = DavServer(lambda: self.vault, f"/d/{self.dav_token}/{NAME}", lambda: self.mount.file_limit,
                        nfc=system.NFC_NAMES)

        @web.middleware
        async def local_only(request, handler):     # stops web pages that rebind their DNS to 127.0.0.1
            if request.host not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
                raise web.HTTPForbidden()
            return await handler(request)

        app = web.Application(middlewares=[local_only])
        ui = f"/ui/{self.ui_token}"
        app.router.add_get(ui + "/api/state", self.get_state)
        app.router.add_get(ui + "/{file:" + self.UI_FILES + "}", self.get_file)
        app.router.add_post(ui + "/api/{action}", self.action)
        app.router.add_route("*", "/{tail:.*}", dav.handle)
        self.runner = web.AppRunner(app, access_log=None)       # the log would contain the tokens
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        self.mount = Mount(self.home, f"http://127.0.0.1:{self.port}/d/{self.dav_token}/{NAME}")
        self.begin()

    async def get_file(self, request: web.Request) -> web.FileResponse:
        return web.FileResponse(UI / (request.match_info["file"] or "index.html"), headers=SECURE)

    async def get_state(self, request: web.Request) -> web.Response:
        waiting = await self.waiting() if self.stage == "ready" else 0
        return web.json_response(self.state() | {"waiting": waiting}, headers=SECURE)

    async def action(self, request: web.Request) -> web.Response:
        handler = getattr(self, "on_" + request.match_info["action"], None)
        if not inspect.iscoroutinefunction(handler):
            raise web.HTTPNotFound()
        try:
            body = await request.json()
            inspect.signature(handler).bind(**body)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest() from None
        try:
            async with self.lock:
                self.error = ""
                result = await handler(**body)
        except (Refused, LoginError, MountError, VaultError, WrongPassphrase) as e:
            self.error = str(e)
            result = {"error": str(e)}
        except Exception as e:
            log.exception("%s failed", request.match_info["action"])
            self.error = f"Something went wrong ({type(e).__name__}). Details are in app.log."
            result = {"error": self.error}
        return web.json_response(result or {}, headers=SECURE)

    def state(self) -> dict:
        s = {"stage": self.stage, "error": self.error, "notice": self.notice, "account": self.account,
             "qr": self.qr_image, "codeSent": self.code_sent, "newVault": self.new_vault,
             "apiId": self.cfg.api_id if self.cfg else None}
        if self.stage == "ready":
            files, size = self.vault.totals()
            m = self.mount
            place = m.place if m.alive else self.place
            s |= {"online": self.tg.online, "files": files, "bytes": size, "syncing": self.syncing,
                  "problems": self.problems, "busy": self.vault.busy,
                  "transfers": [{"path": t.path, "size": t.size, "done": t.done, "state": t.state,
                                 "error": t.error} for t in reversed(self.vault.transfers) if t.size != 0],
                  "drive": {"mounted": m.alive, "mounting": self.mounting, "error": self.mount_error,
                            "installing": self.installing, "needsSetup": self.needs_setup,
                            "mode": m.mode or m.best_mode, "place": place, "label": m.label(place),
                            "places": {p: m.label(p) for p in sorted({*m.places(), place})}},
                  "autostart": system.autostart_on()}
        return s

    # ---------------------------------------------------------------- stages
    def begin(self) -> None:
        try:
            self.cfg = load_config(self.home)
        except SystemExit:                          # no config yet
            self.stage = "setup"
            return
        except (TypeError, ValueError) as e:
            self.stage, self.error = "setup", f"config.toml could not be read ({e})"
            return
        self.background(self.connect())

    def background(self, coro) -> None:
        if self.task and self.task is not asyncio.current_task():
            self.task.cancel()

        async def guarded():
            try:
                await coro
            except BadKeys as e:
                self.stage, self.error = "setup", str(e)
            except NeedPassword:
                self.stage = "password"
            except LoginError as e:
                self.error = str(e)
            except Exception as e:
                log.exception("stage %s failed", self.stage)
                self.error = f"Something went wrong ({type(e).__name__}). Details are in app.log."
        self.task = asyncio.get_running_loop().create_task(guarded())

    async def connect(self) -> None:
        self.stage = "connecting"
        if self.tg:
            await self.tg.close()
        self.tg = self.session_class(self.cfg.api_id, self.cfg.api_hash, self.home)
        if await self.tg.connect():
            await self.open_vault()
        else:
            await self.qr_login()

    async def qr_login(self) -> None:
        self.stage, self.code_sent, self.qr_image = "login", False, ""

        def show(url: str) -> None:
            self.qr_image = segno.make(url, error="m").svg_data_uri(scale=6, border=3, light="#fff")
        await self.tg.qr(show)
        await self.open_vault()

    async def open_vault(self) -> None:
        self.stage, self.qr_image, self.code_sent = "opening", "", False
        self.account = await self.tg.account()
        self.index = self.index or Index(self.home / "index.db")
        saved_id, saved_header = self.index.get_meta("channel_id"), self.index.get_meta("header")
        self.store, cid = await self.tg.open_store(self.cfg.vault_name, int(saved_id) if saved_id else None)
        self.header = await read_header(self.store)
        if self.header is None and saved_header and str(cid) == saved_id:
            # Someone deleted the first message. Without it no other PC could open the vault: restore it.
            self.header = json.loads(saved_header)
            await self.store.put_text(header_record(self.header))
        if self.header is None and saved_id:
            self.notice = "The earlier vault channel is gone from this account. This is a new, empty one."
        self.index.set_meta("channel_id", str(cid))
        self.new_vault = self.header is None
        if self.header and (key := self.saved_key()):
            self.unlocked(key)
        else:
            self.stage = "passphrase"

    def saved_key(self) -> bytes | None:
        try:
            key = system.load_key(self.home)
            open_sealed(key, b64d(self.header["check"]), b"tgv1:check")
            return key
        except (OSError, InvalidTag, ValueError):
            return None

    def unlocked(self, key: bytes) -> None:
        self.index.set_meta("header", json.dumps(self.header))
        self.vault = DriveVault(self.store, self.index, key, self.cfg.chunk_size, self.cfg.workers)
        self.vault.keep_local = system.keep_local
        self.stage = "ready"
        self.start_sync(mount=self.settings.get("automount", True) and not self.needs_setup)

    def start_sync(self, mount: bool = False) -> None:
        self.syncing = True

        async def go():
            try:
                if mount and self.vault.totals()[0]:    # known files: show the drive right away
                    await self.do_mount()
                self.problems = await self.vault.rebuild()
                if mount and not self.mount.alive:
                    await self.do_mount()
            except MountError as e:
                self.mount_error = str(e)
            except Exception as e:
                log.exception("refresh failed")
                self.error = f"Could not read the file list ({type(e).__name__})."
            finally:
                self.syncing = False
        self.sync_task = asyncio.get_running_loop().create_task(go())

    # ---------------------------------------------------------------- buttons: login
    async def on_keys(self, api_id: str, api_hash: str) -> None:
        api_id, api_hash = str(api_id).strip(), api_hash.strip().lower()
        if not re.fullmatch(r"[0-9]{1,10}", api_id) or int(api_id) == 0:
            raise Refused("API ID is only a number, like 1234567.")
        if not re.fullmatch(r"[0-9a-f]{32}", api_hash):
            raise Refused("API Hash is 32 letters and numbers. Copy the whole string.")
        old = self.cfg
        lines = {"api_id": int(api_id), "api_hash": api_hash, "vault_name": old.vault_name if old else NAME,
                 "chunk_mib": old.chunk_mib if old else self.chunk_mib, "workers": old.workers if old else self.workers,
                 "gc_grace_hours": old.gc_grace_hours if old else 24}
        (self.home / "config.toml").write_text(
            "".join(f"{k} = {json.dumps(v)}\n" for k, v in lines.items()), encoding="utf-8")
        self.begin()

    async def on_edit_keys(self) -> None:
        self.need("login", "connecting")
        if self.task:
            self.task.cancel()
        self.stage = "setup"

    async def on_qr(self) -> None:
        self.need("login", "password")
        self.background(self.qr_login())

    async def on_phone(self, phone: str) -> None:
        self.need("login")
        phone = re.sub(r"[\s()-]", "", phone)
        if not re.fullmatch(r"\+[0-9]{7,15}", phone):
            raise Refused("Write the number with the country code, like +91 00000 00000.")
        if self.task:
            self.task.cancel()                      # stop waiting for a QR scan
        self.qr_image = ""
        await self.login_step(self.tg.send_code(phone))
        self.code_sent = True

    async def on_code(self, code: str) -> None:
        self.need("login")
        await self.login_step(self.tg.sign_in(re.sub(r"\D", "", code)), then_open=True)

    async def on_password(self, password: str) -> None:
        self.need("password")
        await self.login_step(self.tg.password(password), then_open=True)

    async def login_step(self, coro, then_open: bool = False) -> None:
        try:
            await coro
        except NeedPassword:
            self.stage = "password"
            return
        except BadKeys:
            self.stage = "setup"
            raise
        if then_open:
            self.background(self.open_vault())
            self.stage = "opening"

    async def on_passphrase(self, passphrase: str, repeat: str = "", remember: bool = False) -> None:
        self.need("passphrase")
        if self.new_vault:
            if len(passphrase) < 12:
                raise Refused("Use at least 12 characters. Four or five random words work well.")
            if passphrase != repeat:
                raise Refused("The two passphrases are not the same.")
            self.header, key = await asyncio.to_thread(new_header, passphrase)
            await self.store.put_text(header_record(self.header))
        else:
            try:
                key = await asyncio.to_thread(unlock, passphrase, self.header)
            except WrongPassphrase:
                raise Refused("That passphrase does not open this vault.") from None
        if remember:
            try:
                await asyncio.to_thread(system.save_key, self.home, key)
            except OSError as e:            # the vault still opens, it only asks again next time
                log.warning("passphrase not remembered: %s", e)
        self.notice = ""
        self.unlocked(key)

    async def on_logout(self) -> None:
        self.need("ready", "passphrase")
        if n := await self.waiting():
            raise Refused(f"{n} file(s) have not reached Telegram yet. Keep the drive mounted until they are "
                          "done, then log out.")
        if not self.tg.online:
            raise Refused("No connection to Telegram. Log out when you are online again.")
        self.stage = "connecting"
        await self.close_vault()
        await self.tg.logout()
        system.forget_key(self.home)
        if self.index:
            self.index.close()
            self.index = None
            (self.home / "index.db").unlink(missing_ok=True)    # only a cache of that account's channel
        self.mount.clear_cache()                    # decrypted copies of that account's files
        self.account, self.tg = "", None
        self.begin()

    # ---------------------------------------------------------------- buttons: drive
    @property
    def place(self) -> str:
        """Where the drive goes: a letter on Windows, a folder on a Mac."""
        return self.settings.get("place") or self.settings.get("letter") or self.mount.default_place()

    @property
    def needs_setup(self) -> bool:
        """Windows without WinFsp and rclone. Offer full mode before falling back: in basic mode files over
        50 MB fail and Windows shows C:'s size on the drive."""
        return not self.mount.alive and self.mount.best_mode == "basic" and not self.settings.get("basic")

    def save_settings(self, **changes) -> None:
        self.settings |= changes
        (self.home / "app.json").write_text(json.dumps(self.settings))

    async def do_mount(self) -> None:
        self.mounting, self.mount_error = True, ""
        try:
            await self.mount.start(self.place)
            self.save_settings(place=self.mount.place)          # the same one next time
        finally:
            self.mounting = False

    async def on_mount(self, place: str) -> None:
        self.need("ready")
        self.mount.check(place)
        self.save_settings(place=place, automount=True)
        if self.mount.best_mode == "basic":
            self.save_settings(basic=True)          # the user chose it
        try:
            await self.do_mount()
        except MountError as e:
            self.mount_error = str(e)
            raise

    async def on_full_mode(self) -> None:
        self.need("ready")
        if self.installing:
            return
        if self.vault.busy:
            raise Refused("Files are still uploading. Try again when they are done.")

        def show(text: str) -> None:
            self.installing = text

        async def go():
            try:
                await system.install_full_mode(self.home, show)
                async with self.lock:
                    if self.stage == "ready" and self.mount.mode != "full":
                        if self.vault.busy:
                            self.notice = "Full mode is ready. When uploads are done, unmount and mount the drive."
                        else:
                            self.save_settings(automount=True)
                            await self.do_mount()
            except MountError as e:
                self.mount_error = str(e)
            except Exception as e:
                log.exception("full mode")
                self.mount_error = f"Full mode could not be turned on ({type(e).__name__}). Details are in app.log."
            finally:
                self.installing = ""
        self.mount_error = ""
        show("Starting")
        self.install_task = asyncio.create_task(go())

    async def on_unmount(self) -> None:
        self.need("ready")
        self.save_settings(automount=False)
        await self.mount.stop()

    async def on_open(self) -> None:
        self.need("ready")
        if not self.mount.alive:
            raise Refused("Mount the drive first.")
        system.open_folder(self.mount.path(self.mount.place))

    async def on_refresh(self) -> None:
        self.need("ready")
        if not self.syncing:
            self.start_sync()

    async def on_cleanup(self, delete: bool = False) -> dict:
        self.need("ready")
        if self.vault.busy:
            raise Refused("Files are still uploading. Try again when they are done.")
        junk = await self.vault.gc(timedelta(hours=self.cfg.gc_grace_hours), delete=delete)
        return {"count": len(junk)}

    async def on_autostart(self, on: bool) -> None:
        system.set_autostart(on)

    async def on_quit_app(self, force: bool = False) -> dict | None:
        # What already waits in the cache of an unmounted drive is no reason to ask.
        waiting = await self.waiting() if self.mount.alive or (self.vault and self.vault.busy) else 0
        if waiting and not force:
            return {"waiting": waiting, "resumes": self.mount.mode == "full"}
        asyncio.get_running_loop().call_later(0.2, self.on_quit)
        return None

    async def on_show_window(self) -> None:
        self.on_show()

    # ---------------------------------------------------------------- helpers
    async def waiting(self) -> int:
        """Files on the drive that are not safely on Telegram. (rclone and the vault may count the same one.)"""
        return max(self.vault.busy if self.vault else 0, await self.mount.pending())

    def need(self, *stages: str) -> None:
        if self.stage not in stages:
            raise Refused("That is not possible right now.")

    async def close_vault(self) -> None:
        if self.sync_task:
            self.sync_task.cancel()
        self.syncing = False
        await self.mount.stop()
        if self.vault:
            await self.vault.close()
        self.vault = None

    async def shutdown(self) -> None:
        for task in (self.task, self.install_task):
            if task:
                task.cancel()
        await self.close_vault()
        if self.index:
            self.index.close()
        if self.tg:
            await self.tg.close()
        await self.runner.cleanup()
