"""Manual check of the rclone drive on a real computer, with pretend Telegram storage.

    python tests/check_full_mode.py <scenario> [drive letter on Windows]

cold     copy in, throw the disk cache away, mount again: everything must come from "Telegram"
resume   quit while a big upload is running; the next start finishes it
outage   "Telegram" is down while files are copied; they arrive once it is back
crash    the app is killed: rclone and the drive must go away too
finder   macOS only: tags and .DS_Store stay off Telegram
"""
import asyncio
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

from aiohttp import web
from fake_app import SlowStore

from tgvault.crypto import new_header
from tgvault.dav import DavServer
from tgvault.drive import DriveVault
from tgvault.index import Index
from tgvault.system import Mount, keep_local

t0 = time.time()
WINDOWS = sys.platform == "win32"


def is_free(place) -> bool:
    if WINDOWS:
        return place in Mount.places()
    from tgvault.keeper import is_mounted
    return not is_mounted(place)


def say(*a):
    print(f"{time.time() - t0:5.1f}s", *a, flush=True)


def sha(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(2**20):
            h.update(b)
    return h.hexdigest()


class Pc:
    """One run of the app on a PC. `home` (index + cache) and `store` (Telegram) outlive it."""
    def __init__(self, home: Path, store, key, place: str, chunk_mib: int = 8):
        self.home, self.place = home, place
        self.v = DriveVault(store, Index(home / "index.db"), key, chunk_mib * 2**20, workers=3)
        self.v.keep_local = keep_local
        self.seen = []

    async def __aenter__(self):
        dav = DavServer(lambda: self.v, "/d/testtoken/tgvault", nfc=not WINDOWS)

        @web.middleware
        async def trace(request, handler):
            resp = await handler(request)
            self.seen.append(f"{request.method} {request.path[19:]} {request.headers.get('Range', '')} -> {resp.status}")
            return resp
        app = web.Application(middlewares=[trace])
        app.router.add_route("*", "/{tail:.*}", dav.handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.m = Mount(self.home, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/d/testtoken/tgvault")
        assert self.m.best_mode == "full", "install WinFsp and rclone first (setup-drive.ps1)"
        await self.v.rebuild()
        await self.m.start(self.place)
        self.drive = Path(self.m.path(self.place))
        say("mounted", self.m.mode)
        return self

    async def settled(self, seconds=90):
        end, quiet = time.time() + seconds, 0
        while time.time() < end:
            quiet = 0 if await self.m.pending() or self.v.busy else quiet + 1
            if quiet == 5:
                return
            await asyncio.sleep(0.3)
        raise AssertionError(f"uploads still pending: {await self.m.pending()}, {self.v.busy}")

    async def __aexit__(self, *exc):
        t = time.time()
        await self.m.stop()
        say(f"unmounted in {time.time() - t:.1f}s, place free: {is_free(self.place)}")
        await self.v.close()
        self.v.index.close()
        await self.runner.cleanup()
        if exc[0]:
            print("\n".join(self.seen[-30:]))
            log = self.home / "rclone.log"
            print("--- rclone.log\n" + (log.read_text(encoding="utf-8")[-3000:] if log.exists() else ""))


async def io(fn, *args):
    """Drive access from a thread. Only calls that release the GIL, or the server here could not answer."""
    return await asyncio.to_thread(fn, *args)


def copy(src, dst):
    command = ["cmd", "/c", "copy"] if WINDOWS else ["cp", "-p"]
    subprocess.run([*command, str(src), str(dst)], check=True, capture_output=True)


def copy_tree(src, dst):
    if WINDOWS:             # robocopy's exit code is 1 when it copied something
        subprocess.run(["robocopy", str(src), str(dst), "/E", "/COPY:DAT", "/NJH", "/NJS", "/R:0"], capture_output=True)
    else:
        subprocess.run(["cp", "-Rp", str(src), str(dst)], check=True)


async def cold(tmp, store, key, place):
    src = tmp / "src"
    src.mkdir()
    (src / "big.bin").write_bytes(os.urandom(130 * 2**20 + 7))
    (src / "फोटो & 100%.jpg").write_bytes(os.urandom(300_000))
    (src / "empty.txt").write_bytes(b"")
    os.utime(src / "फोटो & 100%.jpg", (1e9, 1e9))
    want = {p.name: (sha(p), p.stat().st_mtime) for p in src.iterdir()}
    async with Pc(tmp, store, key, place) as pc:
        t = time.time()
        await io(copy_tree, src, pc.drive / "in")
        say(f"copy finished in {time.time() - t:.1f}s")
        await pc.settled()
        say("uploaded:", [(n.name, n.size) for n in pc.v.children("/in")])
        assert await pc.v.verify(deep=True) == []
    shutil.rmtree(tmp / "cache")
    (tmp / "index.db").unlink()                                 # a new PC: only Telegram is left
    async with Pc(tmp, store, key, place) as pc:
        for name, (digest, mtime) in want.items():
            t = time.time()
            assert await io(sha, pc.drive / "in" / name) == digest, name
            got = (await io(os.stat, pc.drive / "in" / name)).st_mtime
            assert abs(got - mtime) < 2, (name, got, mtime)
            say(f"read {name} from Telegram, same bytes and time ({time.time() - t:.1f}s)")

        def middle():
            with open(pc.drive / "in" / "big.bin", "rb") as f:
                f.seek(100 * 2**20)
                return f.read(1000)
        with open(src / "big.bin", "rb") as f:
            f.seek(100 * 2**20)
            assert await io(middle) == f.read(1000)
        await io((pc.drive / "in").rename, pc.drive / "renamed")
        await io((pc.drive / "renamed/empty.txt").unlink)
        await io((pc.drive / "new folder").mkdir)
        await pc.settled()
        assert [n.name for n in pc.v.children("/")] == ["new folder", "renamed"]
        assert [n.name for n in pc.v.children("/renamed")] == ["big.bin", "फोटो & 100%.jpg"]
        say("rename, delete, new folder reached Telegram")


async def resume(tmp, store, key, place):
    src = tmp / "big.bin"
    src.write_bytes(os.urandom(60 * 2**20))
    store.mib_per_second = 4                                    # three parallel chunks: about 5 s
    async with Pc(tmp, store, key, place) as pc:
        t = time.time()
        await io(copy, src, pc.drive / "big.bin")
        say(f"copy returned after {time.time() - t:.1f}s, pending: {await pc.m.pending()}")
        for _ in range(40):
            if pc.v.transfers:
                break
            await asyncio.sleep(0.1)
        await asyncio.sleep(1)
        assert pc.v.index.latest("/big.bin") is None, "already uploaded, nothing tested"
        say("quitting in the middle of the upload")
    assert await pc.m.pending() == 1, "the app must know about it while unmounted"
    store.mib_per_second = 0
    async with Pc(tmp, store, key, place) as pc:
        await asyncio.sleep(1)
        await pc.settled()
        row = pc.v.index.latest("/big.bin")
        assert row and row["sha256"] == sha(src), "the file never arrived"
        assert await pc.v.verify(deep=True) == []
        assert await pc.v.gc(timedelta(0)) == [], "the aborted upload left chunks behind"
        assert [p.name for p in (tmp / "cache/vfs").iterdir()] == ["tgvault"], "a new cache for every start"
        say("upload finished after the restart, sha256 matches, nothing left over")
    assert await pc.m.pending() == 0


async def outage(tmp, store, key, place):
    src = tmp / "doc.bin"
    src.write_bytes(os.urandom(20 * 2**20))
    async with Pc(tmp, store, key, place) as pc:
        store.fail_after = 0
        await io(copy, src, pc.drive / "doc.bin")
        await asyncio.sleep(6)
        say("down:", [(t.state, t.error) for t in pc.v.transfers], "pending:", await pc.m.pending())
        assert await pc.m.pending() == 1 and pc.v.index.latest("/doc.bin") is None
        store.fail_after = None
        await pc.settled()
        assert pc.v.index.latest("/doc.bin")["sha256"] == sha(src)
        say("arrived after the outage")


async def crash(tmp, store, key, place):
    code = ("import asyncio, sys, os; sys.path.insert(0, 'tests')\n"
            "from check_full_mode import *\n"
            "async def main():\n"
            f"    pc = Pc(Path(r'{tmp}'), SlowStore(), b'k' * 32, {place!r})\n"
            "    await pc.__aenter__(); print('pid', pc.m.proc.pid, flush=True); os._exit(1)\n"
            "asyncio.run(main())")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=40)
    assert "pid" in out.stdout, out.stdout + out.stderr
    for _ in range(50):
        if is_free(place):
            say("app killed: the drive is gone too")
            break
        await asyncio.sleep(0.2)
    else:
        raise AssertionError("the dead drive is still there")


async def finder(tmp, store, key, place):
    src = tmp / "photo.jpg"
    src.write_bytes(os.urandom(2 * 2**20))
    subprocess.run(["xattr", "-w", "com.apple.metadata:_kMDItemUserTags", "red", str(src)], check=True)
    async with Pc(tmp, store, key, place) as pc:
        await io(copy, src, pc.drive / "photo.jpg")                 # cp -p copies the tag, as a ._ file on NFS
        await io((pc.drive / ".DS_Store").write_bytes, b"positions")
        await io((pc.drive / "cafe\u0301.txt").write_text, "accent")
        await pc.settled()
        say("kept in memory:", sorted(pc.v.local))
        assert "/.DS_Store" in pc.v.local and [n.name for n in pc.v.children("/") if n.row] == ["caf\u00e9.txt", "photo.jpg"]
        assert await io((pc.drive / "cafe\u0301.txt").read_text) == "accent"


async def main() -> None:
    scenario, place = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else Mount.default_place()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        _, key = new_header("x" * 12, n=2**14)
        await asyncio.wait_for(globals()[scenario](Path(d), SlowStore(), key, place), 150)
    print("PASS", scenario)


if __name__ == "__main__":
    asyncio.run(main())
