"""Android: there is no drive to mount. phone.py offers the files instead; the rest is done by Java (Native.java)."""
from __future__ import annotations

from pathlib import Path

from .mount import MountError, RcloneMount

__all__ = ["Mount", "save_key", "load_key", "forget_key", "autostart_on", "set_autostart", "lock_file", "message",
           "open_folder", "prepare", "start_tray", "start_window", "NFC_NAMES", "keep_local", "install_full_mode",
           "set_native"]

NFC_NAMES = False
native = None           # the Java class app.golder.Native, or a fake in the tests


def set_native(n) -> None:
    global native
    native = n


class Mount(RcloneMount):
    best_mode = "full"
    file_limit = None
    alive = False

    @staticmethod
    def check(place: str) -> None:
        raise MountError("A phone has no drives.")

    @staticmethod
    def places() -> list[str]:
        return []

    @staticmethod
    def default_place() -> str:
        return "phone"

    @staticmethod
    def label(place: str) -> str:
        return place

    async def start(self, place: str) -> None:
        self.check(place)

    async def stop(self) -> None:
        pass


# The vault key is locked with a key that never leaves Android's Keystore.
def save_key(home: Path, key: bytes) -> None:
    (home / "key.bin").write_text(str(native.seal(key.hex())))


def load_key(home: Path) -> bytes:
    """Raises OSError if there is none."""
    sealed = (home / "key.bin").read_text()
    try:
        return bytes.fromhex(str(native.unseal(sealed)))
    except Exception as e:      # e.g. the Keystore was reset with the screen lock
        raise OSError(f"the saved key cannot be read: {e}") from None


def forget_key(home: Path) -> None:
    (home / "key.bin").unlink(missing_ok=True)


def keep_local(_path: str) -> bool:
    return False


async def install_full_mode(_home: Path, _show) -> None:
    pass


def autostart_on() -> bool:
    return False


def _unused(*_args):
    raise NotImplementedError


set_autostart = lock_file = message = open_folder = prepare = start_tray = start_window = _unused
