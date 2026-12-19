"""Windows: a drive letter, DPAPI, the Run key, a tray icon.

full   rclone + WinFsp: any file size, disk cache, uploads continue in the background
basic  built into Windows (net use): nothing to install, but Windows cannot read files over 50 MB
"""
from __future__ import annotations

import asyncio
import ctypes
import msvcrt
import os
import re
import shutil
import subprocess
import sys
import winreg
from pathlib import Path

from . import NAME, fullmode
from .mount import MountError, RcloneMount
from .winsec import die_with_me, free_letters, mapped_to, protect, unprotect

__all__ = ["Mount", "save_key", "load_key", "forget_key", "autostart_on", "set_autostart", "lock_file", "message",
           "open_folder", "prepare", "start_tray", "start_window", "NFC_NAMES", "keep_local", "install_full_mode"]

NO_WINDOW = subprocess.CREATE_NO_WINDOW
WEBCLIENT = r"SYSTEM\CurrentControlSet\Services\WebClient\Parameters"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
OLD_NAME = "tgvault"
NFC_NAMES = False


def keep_local(_path: str) -> bool:
    return False


# -------------------------------------------------------------------- drive
def find_rclone(home: Path) -> str | None:
    if found := shutil.which("rclone"):
        return found
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet"     # PATH is old until a new login
    for p in (home / "bin/rclone.exe", *winget.glob("Links/rclone.exe"),
              *winget.glob("Packages/Rclone.Rclone_*/*/rclone.exe")):
        if p.is_file():
            return str(p)
    return None


def has_winfsp() -> bool:
    return any((Path(os.environ.get(v, "C:/nope")) / "WinFsp/bin/winfsp-x64.dll").is_file()
               for v in ("ProgramFiles(x86)", "ProgramFiles"))


async def install_full_mode(home: Path, show) -> None:
    """show(text) reports progress. Raises MountError."""
    if not find_rclone(home):
        await fullmode.install_rclone(home, show)
    if not has_winfsp():
        await fullmode.install_winfsp(show)
        if not has_winfsp():
            raise MountError("WinFsp was not installed. Try again and select Yes when Windows asks.")


class Mount(RcloneMount):
    @staticmethod
    def check(place: str) -> None:
        if not re.fullmatch("[D-Z]", place):
            raise MountError("Choose a letter from D to Z.")

    @staticmethod
    def places() -> list[str]:
        return free_letters()

    @staticmethod
    def default_place() -> str:
        free = free_letters()
        return "T" if "T" in free else (free or ["T"])[-1]

    @staticmethod
    def path(place: str) -> str:
        return f"{place}:\\"

    @staticmethod
    def label(place: str) -> str:
        return f"{place}:"

    @property
    def best_mode(self) -> str:
        return "full" if has_winfsp() and find_rclone(self.home) else "basic"

    @property
    def alive(self) -> bool:
        if self.mode == "full":
            return self.proc is not None and self.proc.returncode is None
        return self.mode == "basic" and mapped_to(self.place) is not None

    @property
    def file_limit(self) -> int | None:
        """Basic mode: Windows writes bigger files to the drive but then cannot read them back."""
        if self.mode != "basic":
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WEBCLIENT) as k:
                return winreg.QueryValueEx(k, "FileSizeLimitInBytes")[0]
        except OSError:
            return 50_000_000

    async def start(self, place: str) -> None:
        if self.mode:
            await self.stop()
        self._unsent = None
        left_over = mapped_to(place) or ""
        if left_over.startswith("\\\\127.0.0.1@") and left_over.endswith((f"\\{NAME}", "\\tgvault")):
            await self._net_use(f"{place}:", "/delete", "/y")       # from a run that crashed
        if place not in free_letters():
            raise MountError(f"{place}: is already in use, choose another letter")
        mode = self.best_mode
        if mode == "full":
            await self.run_rclone([find_rclone(self.home)], "mount", "tgvault:", f"{place}:", "--network-mode",
                                  "--volname", f"\\\\{NAME}-{place}\\{NAME}",     # must be unique on the PC
                                  creationflags=NO_WINDOW)
            die_with_me(self.proc.pid)      # never leave a dead drive behind if the app crashes
            await self.wait_until(lambda: place not in free_letters())
        else:
            code, out = await self._net_use(f"{place}:", self.url, "/persistent:no")
            if code:
                raise MountError("Windows could not connect the drive. Check that the 'WebClient' service is "
                                 f"not disabled. ({' '.join(out.split()) or code})")
        self.place, self.mode = place, mode

    async def stop(self) -> None:
        mode, place, self.mode, self._unsent = self.mode, self.place, None, None
        if mode == "full":
            await self.quit_rclone()
        elif mode == "basic" and mapped_to(place):
            await self._net_use(f"{place}:", "/delete", "/y")

    @staticmethod
    async def _net_use(*args: str) -> tuple[int, str]:
        proc = await asyncio.create_subprocess_exec(
            "net", "use", *args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=NO_WINDOW)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 60)
        except TimeoutError:
            proc.kill()
            return 1, "timed out"
        return proc.returncode, out.decode("oem", "replace")


# -------------------------------------------------------------------- vault key
def save_key(home: Path, key: bytes) -> None:
    (home / "key.dpapi").write_bytes(protect(key))


def load_key(home: Path) -> bytes:
    """Raises OSError if there is none."""
    return unprotect((home / "key.dpapi").read_bytes())


def forget_key(home: Path) -> None:
    (home / "key.dpapi").unlink(missing_ok=True)


# -------------------------------------------------------------------- start at login
def autostart_command() -> str:
    if getattr(sys, "frozen", False):           # Golder.exe
        return f'"{sys.executable}" --tray'
    return f'"{Path(sys.executable).with_name("pythonw.exe")}" -m tgvault.shell --tray'


def autostart_on() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, NAME)[0] == autostart_command()
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        for old in (NAME, OLD_NAME):
            try:
                winreg.DeleteValue(k, old)
            except FileNotFoundError:
                pass
        if on:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, autostart_command())


def move_autostart() -> None:
    """Someone turned it on while the app was still called tgvault."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, OLD_NAME)
    except OSError:
        return
    set_autostart(True)


# -------------------------------------------------------------------- shell
def lock_file(f) -> None:
    """Raises OSError if another process holds it."""
    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)


def message(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, NAME, 0x40)


def open_folder(path: str) -> None:
    subprocess.Popen(["explorer.exe", path])


def prepare(home: Path) -> None:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(NAME)
    if home == Path.home() / ".tgvault":        # not for test runs with their own folder
        move_autostart()


def start_tray(shell, icon: Path):
    """Returns a function that removes the icon."""
    import pystray
    from PIL import Image
    tray = pystray.Icon(NAME, Image.open(icon), NAME, pystray.Menu(
        pystray.MenuItem(f"Open {NAME}", lambda: shell.show(), default=True),
        pystray.MenuItem("Quit", lambda: shell.ask_quit())))
    tray.run_detached()
    return tray.stop


def start_window(_shell, ui: Path) -> None:
    import webview
    webview.start(icon=str(ui / "icon.ico"))
