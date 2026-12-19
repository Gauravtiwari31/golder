"""Start the app: background loop, window, tray icon.   `golder-app` or `python -m tgvault.shell`"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import threading
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import NAME, system
from .app import UI, App
from .config import home_dir

log = logging.getLogger("tgvault")


def only_instance(home: Path):
    """Returns the lock file, or None if the app already runs (Telethon sessions cannot be shared)."""
    f = (home / "app.lock").open("a")
    try:
        system.lock_file(f)
        return f
    except OSError:
        f.close()
        return None


def show_running(home: Path) -> None:
    try:
        url = (home / "app.url").read_text()
        urllib.request.urlopen(urllib.request.Request(
            url + "api/show_window", data=b"{}", headers={"Content-Type": "application/json"}), timeout=5)
    except (OSError, ValueError):
        system.message(f"{NAME} is already running.")


class Shell:
    def __init__(self, app: App, hidden: bool):
        self.app, self.hidden = app, hidden
        self.loop = asyncio.new_event_loop()
        self.window = None
        self.stopping: asyncio.Task | None = None
        self.done = False           # everything saved, the process may end

    def run(self) -> None:
        ready = threading.Event()

        async def serve():
            await self.app.serve()
            (self.app.home / "app.url").write_text(self.app.url)
            ready.set()

        def loop_thread():
            asyncio.set_event_loop(self.loop)
            self.first = self.loop.create_task(serve())
            self.loop.run_forever()

        threading.Thread(target=loop_thread, daemon=True).start()
        if not ready.wait(15):
            raise SystemExit("the app did not start, see app.log")
        self.app.on_show, self.app.on_quit = self.show, self.quit
        self.remove_tray = system.start_tray(self, UI / "icon.png")
        self.start_window()

    def start_window(self) -> None:
        import webview
        self.window = webview.create_window(NAME, self.app.url, width=480, height=760, min_size=(400, 560),
                                            hidden=self.hidden)
        self.window.events.closing += self.closing
        try:
            system.start_window(self, UI)
        except Exception:                           # no WebView2: the same page works in a browser
            log.exception("no window, using the browser")
            self.window = None
            if not self.hidden:
                self.show()
            threading.Event().wait()

    def closing(self) -> bool:
        """Closing the window keeps the drive mounted. Quit is in the tray or menu bar icon and in the window."""
        if self.done:
            return True
        threading.Thread(target=self.window.hide, daemon=True).start()
        return False

    def show(self) -> None:
        if self.window:
            self.window.show()
            self.window.restore()
        else:
            webbrowser.open(self.app.url)

    def ask_quit(self) -> None:
        busy = asyncio.run_coroutine_threadsafe(self.app.on_quit_app(), self.loop).result(10)
        if busy:                                    # uploads are running: let the window ask
            self.app.notice = f"{busy['waiting']} file(s) are still uploading. Press Quit below to stop anyway."
            self.show()

    async def _shutdown(self) -> None:
        if self.stopping is None:
            self.stopping = asyncio.create_task(self._stop())
        await asyncio.shield(self.stopping)

    async def _stop(self) -> None:
        try:
            await asyncio.wait_for(self.app.shutdown(), 60)
        except Exception:
            log.exception("shutdown")
        (self.app.home / "app.url").unlink(missing_ok=True)
        self.done = True

    def shutdown(self) -> None:
        """Unmount and save everything. For other threads than the loop's."""
        asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop).result(70)

    def quit(self) -> None:                         # called on the loop thread
        async def stop():
            await self._shutdown()
            self.remove_tray()
            if self.window:
                self.window.destroy()
            else:
                os._exit(0)
        self.last = self.loop.create_task(stop())


def main() -> None:
    p = argparse.ArgumentParser(prog="golder-app")
    p.add_argument("--tray", action="store_true", help="start without opening the window")
    args = p.parse_args()
    home = home_dir()
    home.mkdir(parents=True, exist_ok=True)
    system.prepare(home)
    lock = only_instance(home)
    if lock is None:
        show_running(home)
        return
    handler = RotatingFileHandler(home / "app.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    Shell(App(home), args.tray).run()


if __name__ == "__main__":
    main()
