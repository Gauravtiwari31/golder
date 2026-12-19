"""Windows: fetch rclone and WinFsp for the "Turn on full mode" button. Fixed versions, checked by hash."""
from __future__ import annotations

import asyncio
import hashlib
import io
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout

from .mount import MountError

RCLONE = ("https://downloads.rclone.org/v1.76.1/rclone-v1.76.1-windows-amd64.zip",
          "dd427474e0cdb8bf1461c742340c893f153ec7bede92e5c1c80659248ec1dfa8")
WINFSP = ("https://github.com/winfsp/winfsp/releases/download/v2.2/winfsp-2.2.26323.msi",
          "36ce01f9eedbbe6842b7fb4bedc79d7d4f71983e8aceb6877b46a07b331c7e19")


async def download(source: tuple[str, str], label: str, show) -> bytes:
    url, sha256 = source
    data = bytearray()
    try:
        async with ClientSession(timeout=ClientTimeout(total=None, sock_connect=30, sock_read=60), trust_env=True) as s:
            async with s.get(url) as r:
                r.raise_for_status()
                async for part in r.content.iter_chunked(2**18):
                    data += part
                    if r.content_length:
                        show(f"Downloading {label}: {100 * len(data) // r.content_length}%")
    except (OSError, ClientError, TimeoutError):
        raise MountError(f"Could not download {label}. Check your internet connection and try again.") from None
    if hashlib.sha256(data).hexdigest() != sha256:
        raise MountError(f"The {label} download is damaged. Try again.")
    return bytes(data)


async def install_rclone(home: Path, show) -> None:
    data = await download(RCLONE, "rclone", show)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        exe = z.read(next(n for n in z.namelist() if n.endswith("/rclone.exe")))
    target = home / "bin/rclone.exe"
    target.parent.mkdir(exist_ok=True)
    part = target.with_suffix(".part")
    part.write_bytes(exe)
    os.replace(part, target)


async def install_winfsp(show) -> None:
    data = await download(WINFSP, "WinFsp", show)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        msi = Path(d) / "winfsp.msi"
        msi.write_bytes(data)
        show("Installing WinFsp. Select Yes when Windows asks.")
        command = ("$p = Start-Process msiexec -Verb RunAs -Wait -PassThru -ArgumentList "
                   "('/i \"' + $env:GOLDER_MSI + '\" /passive /norestart'); exit $p.ExitCode")
        proc = await asyncio.create_subprocess_exec(
            "powershell", "-NoProfile", "-Command", command, env=os.environ | {"GOLDER_MSI": str(msi)},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        await proc.wait()
