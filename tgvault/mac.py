"""macOS: a folder in the home directory, the login Keychain, a LaunchAgent, a menu bar icon.

The drive is `rclone nfsmount`: rclone serves NFS on 127.0.0.1 and macOS mounts it with its own client,
so no kernel extension and no admin password are needed.
"""
from __future__ import annotations

import asyncio
import fcntl
import os
import plistlib
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath

from . import NAME
from .keeper import force_unmount, is_mounted
from .mount import MountError, RcloneMount

__all__ = ["Mount", "save_key", "load_key", "forget_key", "autostart_on", "set_autostart", "lock_file", "message",
           "open_folder", "prepare", "start_tray", "start_window", "NFC_NAMES", "keep_local", "install_full_mode"]

NFC_NAMES = True        # macOS may send é as e + accent; stored as one letter, like Windows does
AGENT = Path.home() / f"Library/LaunchAgents/{NAME}.plist"
APP = Path.home() / f"Applications/{NAME}.app"


def keep_local(path: str) -> bool:
    """Finder writes these next to every file on a network drive (window positions, tags, icons). They stay
    in memory: uploading them would triple the number of Telegram messages."""
    name = PurePosixPath(path).name
    return name == ".DS_Store" or name.startswith("._")


# -------------------------------------------------------------------- drive
def find_rclone(home: Path) -> str | None:
    for p in (home / "bin/rclone", Path("/opt/homebrew/bin/rclone"), Path("/usr/local/bin/rclone")):
        if p.is_file():
            return str(p)
    return shutil.which("rclone")


async def install_full_mode(_home: Path, _show) -> None:
    """Nothing to do: the installer brings rclone, and macOS needs no driver."""


class Mount(RcloneMount):
    best_mode = "full"
    file_limit = None
    _looked, _there = 0.0, False

    @staticmethod
    def default_place() -> str:
        return str(Path.home() / NAME)

    @classmethod
    def check(cls, place: str) -> None:
        if place != cls.default_place():
            raise MountError(f"The drive opens at {cls.default_place()}.")

    @classmethod
    def places(cls) -> list[str]:
        return [cls.default_place()]

    @staticmethod
    def path(place: str) -> str:
        return place

    @staticmethod
    def label(place: str) -> str:
        return place.replace(str(Path.home()), "~", 1)

    @property
    def alive(self) -> bool:
        if self.mode is None or self.proc is None or self.proc.returncode is not None:
            return False
        if time.monotonic() - self._looked > 3:         # it can be ejected in Finder
            self._looked, self._there = time.monotonic(), is_mounted(self.place)
        return self._there

    async def start(self, place: str) -> None:
        if self.mode:
            await self.stop()
        self._unsent = None
        rclone = find_rclone(self.home)
        if rclone is None:
            raise MountError("rclone is missing. Run install-mac.sh again.")
        await asyncio.to_thread(force_unmount, place)   # from a run that crashed
        folder = Path(place)
        try:
            folder.mkdir(exist_ok=True)
            (folder / ".DS_Store").unlink(missing_ok=True)
            if any(folder.iterdir()):
                raise MountError(f"The folder {self.label(place)} has files in it. Move them, then mount again.")
        except OSError as e:
            raise MountError(f"Could not create {self.label(place)} ({e.strerror})") from None
        await self.run_rclone([sys.executable, "-m", "tgvault.keeper", place, rclone], "nfsmount", "tgvault:", place,
                              "-o", "locallocks",       # apps that lock files; rclone has no lock server
                              stdin=subprocess.PIPE)
        await self.wait_until(lambda: is_mounted(place))
        self.place, self.mode, self._looked = place, "full", 0.0

    async def stop(self) -> None:
        mode, self.mode, self._unsent = self.mode, None, None
        if mode:
            await self.quit_rclone()
            if self.proc.stdin:
                self.proc.stdin.close()
            await asyncio.to_thread(force_unmount, self.place)      # in case even the keeper was killed


# -------------------------------------------------------------------- vault key
# The `security` tool instead of the Python binary: the Keychain entry then survives Python updates.
def _security(*args: str, commands: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["security", *args], input=commands, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise OSError("the Keychain did not answer") from None


def load_key(home: Path) -> bytes:
    """Raises OSError if there is none."""
    r = _security("find-generic-password", "-s", NAME, "-a", str(home), "-w")
    try:
        if r.returncode == 0:
            return bytes.fromhex(r.stdout.strip())
    except ValueError:
        pass
    raise OSError("no key in the Keychain")


def save_key(home: Path, key: bytes) -> None:
    account = str(home).replace("\\", "\\\\").replace('"', '\\"')
    # Through stdin: command line arguments are visible to other programs.
    _security("-i", commands=f'add-generic-password -U -s {NAME} -a "{account}" -w {key.hex()}\n')
    if load_key(home) != key:
        raise OSError("the Keychain did not save the key")


def forget_key(home: Path) -> None:
    _security("delete-generic-password", "-s", NAME, "-a", str(home))


# -------------------------------------------------------------------- start at login
def autostart_on() -> bool:
    return AGENT.is_file()


def set_autostart(on: bool) -> None:
    if not on:
        AGENT.unlink(missing_ok=True)
        return
    command = (["/usr/bin/open", "-g", str(APP), "--args", "--tray"] if APP.exists()
               else [sys.executable, "-m", "tgvault.shell", "--tray"])
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    with AGENT.open("wb") as f:
        plistlib.dump({"Label": NAME, "ProgramArguments": command, "RunAtLoad": True}, f)


# -------------------------------------------------------------------- shell
def lock_file(f) -> None:
    """Raises OSError if another process holds it."""
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def message(text: str) -> None:
    subprocess.run(["osascript", "-e", "on run argv", "-e", 'display dialog (item 1 of argv) buttons {"OK"}',
                    "-e", "end run", text], capture_output=True)


def open_folder(path: str) -> None:
    subprocess.Popen(["open", path])


def prepare(home: Path) -> None:
    home.chmod(0o700)                       # the Telegram login is in here; home folders are readable on a Mac
    os.umask(0o077)


def start_tray(shell, icon: Path):
    """The menu bar icon. Returns a function that removes it."""
    import AppKit
    from Foundation import NSObject
    from PyObjCTools import AppHelper

    class Menu(NSObject):
        def open_(self, _sender):
            shell.show()

        def quit_(self, _sender):
            AppKit.NSApp.terminate_(None)

    app = AppKit.NSApplication.sharedApplication()
    image = AppKit.NSImage.alloc().initWithContentsOfFile_(str(icon))
    app.setApplicationIconImage_(image)
    small = image.copy()
    small.setSize_((18, 18))
    item = AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(AppKit.NSVariableStatusItemLength)
    item.button().setImage_(small)
    item.button().setToolTip_(NAME)
    target, menu = Menu.alloc().init(), AppKit.NSMenu.alloc().init()
    for title, action in ((f"Open {NAME}", "open:"), ("Quit", "quit:")):
        menu.addItemWithTitle_action_keyEquivalent_(title, action, "").setTarget_(target)
    item.setMenu_(menu)
    shell.keep = (item, target)             # AppKit does not own these
    return lambda: AppHelper.callAfter(AppKit.NSStatusBar.systemStatusBar().removeStatusItem_, item)


def start_window(shell, _ui: Path) -> None:
    import AppKit
    import objc
    import webview
    from PyObjCTools import AppHelper
    from webview.platforms.cocoa import BrowserView

    # pywebview would turn Cmd+Q, Quit and a macOS logout into "close the window", which only hides it here.
    def applicationShouldTerminate_(_self, app):
        if shell.done:
            return AppKit.NSTerminateNow

        def finish():
            shell.shutdown()
            AppHelper.callAfter(app.replyToApplicationShouldTerminate_, True)
        threading.Thread(target=finish, daemon=True).start()
        return AppKit.NSTerminateLater      # unfinished uploads stay in the cache and continue next time

    def applicationShouldHandleReopen_hasVisibleWindows_(_self, _app, _visible):
        shell.show()                        # a click on the Dock icon, or opening the app again
        return True

    objc.classAddMethods(BrowserView.AppDelegate, [
        objc.selector(applicationShouldTerminate_, selector=b"applicationShouldTerminate:", signature=b"Q@:@"),
        objc.selector(applicationShouldHandleReopen_hasVisibleWindows_,
                      selector=b"applicationShouldHandleReopen:hasVisibleWindows:", signature=b"Z@:@Z")])
    webview.start()
