"""macOS: runs rclone for the app and never leaves a dead network drive behind.

    python -m tgvault.keeper <folder> <rclone command...>

If rclone or the app dies while the drive is mounted, every program that touches the folder would hang.
The app holds this process's stdin open. When the app ends, for whatever reason, the pipe closes, rclone
gets a normal stop signal (unfinished uploads stay in its cache) and the folder is unmounted.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from contextlib import suppress

FORCE = [["umount", "-f"], ["diskutil", "unmount", "force"]]


def is_mounted(folder: str) -> bool:
    """Reads the system's mount table. Looking into the folder itself could hang."""
    out = subprocess.run(["mount"], capture_output=True, text=True, errors="replace").stdout
    return f" on {os.path.realpath(os.path.dirname(folder))}/{os.path.basename(folder)} " in out


def force_unmount(folder: str) -> None:
    for command in FORCE:
        if not is_mounted(folder):
            return
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run([*command, folder], capture_output=True, timeout=20)


def main() -> None:
    folder, *command = sys.argv[1:]
    rclone = subprocess.Popen(command, stdin=subprocess.DEVNULL)

    def wait_for_app() -> None:
        sys.stdin.buffer.read()             # returns when the app is gone
        rclone.terminate()
        try:
            rclone.wait(20)
        except subprocess.TimeoutExpired:
            rclone.kill()

    threading.Thread(target=wait_for_app, daemon=True).start()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: rclone.terminate())
    code = rclone.wait()
    force_unmount(folder)
    with suppress(OSError):                 # an empty folder left here would look like the drive
        os.rmdir(folder)
    os._exit(code if code >= 0 else 1)      # the thread above may still sit in read()


if __name__ == "__main__":
    main()
