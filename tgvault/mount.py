"""Shared half of mounting: run rclone against the local WebDAV server and ask it what is still uploading.
The other half is per system: windows.py (drive letter) and mac.py (folder)."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import socket
import subprocess
from pathlib import Path

from aiohttp import BasicAuth, ClientError, ClientSession, ClientTimeout


class MountError(Exception):
    pass


class RcloneMount:
    def __init__(self, home: Path, url: str, cache_gib: int = 10):
        self.home, self.url, self.cache_gib = home, url, cache_gib
        self.place: str | None = None       # "T" on Windows, "/Users/me/Golder" on a Mac
        self.mode: str | None = None        # None = not mounted
        self.proc: asyncio.subprocess.Process | None = None
        self.rc: tuple[str, BasicAuth] | None = None
        self._unsent: int | None = None

    async def run_rclone(self, launcher: list[str], *args: str, **popen) -> None:
        """Start `<launcher> <args> <common options>`. The caller waits until the drive is there."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        user, password = "tgvault", secrets.token_urlsafe(24)
        self.rc = f"http://127.0.0.1:{port}", BasicAuth(user, password)
        # A config file, not RCLONE_CONFIG_* variables: with those rclone adds a hash of the URL to the
        # cache folder's name. The URL is new on every start, so unfinished uploads would be lost.
        # vendor owncloud = it may send the original file time.
        # The name [tgvault] is also the cache folder's name, so it must never change.
        config = self.home / "rclone.conf"
        config.write_text(f"[tgvault]\ntype = webdav\nurl = {self.url}\nvendor = owncloud\n", encoding="utf-8")
        self.proc = await asyncio.create_subprocess_exec(
            *launcher, *args, "--config", str(config),
            "--vfs-cache-mode", "full", "--cache-dir", str(self.home / "cache"),
            "--vfs-cache-max-size", f"{self.cache_gib}G", "--vfs-write-back", "1s",
            "--dir-cache-time", "30s", "--timeout", "1h",   # a big upload answers only when it is done
            "--rc", "--rc-addr", f"127.0.0.1:{port}",
            "--log-file", str(self.home / "rclone.log"), "--log-level", "NOTICE",
            env=os.environ | {"RCLONE_RC_USER": user, "RCLONE_RC_PASS": password},      # not on the command line
            **{"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} | popen)

    async def wait_until(self, mounted) -> None:
        for _ in range(240):                # the first start is slow: the system scans the new program
            if self.proc.returncode is not None:
                raise MountError(f"rclone stopped, see {self.home / 'rclone.log'}")
            if mounted():
                return
            await asyncio.sleep(0.25)
        await self.quit_rclone()
        raise MountError("the drive did not appear within a minute, see rclone.log")

    async def quit_rclone(self) -> None:
        if self.proc is None or self.proc.returncode is not None:
            return
        try:                                # a clean exit keeps unfinished uploads in the cache
            await self._rc("core/quit")
            await asyncio.wait_for(self.proc.wait(), 30)
        except (OSError, ClientError, TimeoutError):
            if self.proc.returncode is None:
                self.proc.kill()
                await self.proc.wait()

    async def pending(self) -> int:
        """Files copied to the drive that have not reached Telegram. They stay in the disk cache, also
        when the drive is unmounted, and continue with the next mount."""
        if self.mode != "full" or not self.alive:
            if self._unsent is None:
                self._unsent = await asyncio.to_thread(self._count_unsent)
            return self._unsent
        try:
            disk = (await self._rc("vfs/stats")).get("diskCache", {})
            return disk.get("uploadsInProgress", 0) + disk.get("uploadsQueued", 0)
        except (OSError, ClientError, TimeoutError):
            return 0

    def _count_unsent(self) -> int:
        n = 0
        for p in (self.home / "cache/vfsMeta").rglob("*"):
            try:
                n += p.is_file() and json.loads(p.read_bytes()).get("Dirty") is True
            except (OSError, ValueError):
                pass
        return n

    def clear_cache(self) -> None:
        shutil.rmtree(self.home / "cache", ignore_errors=True)
        self._unsent = None

    async def _rc(self, command: str) -> dict:
        base, auth = self.rc
        async with ClientSession(auth=auth, timeout=ClientTimeout(total=5)) as s:
            async with s.post(f"{base}/{command}", json={}) as r:
                return await r.json()
