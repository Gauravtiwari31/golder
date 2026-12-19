"""Manual check on a real computer: mount a fake vault and use it through normal file calls.

    python tests/check_mount.py [drive letter on Windows] [MiB]

The file calls run in a second process, like Explorer does. (In one process they would deadlock:
os.utime holds the GIL, so the server inside the same Python could not answer.)
"""
import asyncio
import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from aiohttp import web
from fakes import MemoryStore

from tgvault.crypto import new_header
from tgvault.dav import DavServer
from tgvault.drive import DriveVault
from tgvault.index import Index
from tgvault.system import Mount
from tgvault.vault import header_record


def use_drive(root: Path, tmp: Path, big_mib: int) -> None:
    def step(name, fn):
        t = time.time()
        fn()
        print(f"  ok  {name}  ({time.time() - t:.1f}s)", flush=True)

    src = tmp / "src"
    (src / "sub folder").mkdir(parents=True)
    (src / "नमस्ते & 100%.txt").write_text("hello", encoding="utf-8")
    (src / "sub folder" / "big.bin").write_bytes(os.urandom(big_mib * 2**20 + 13))
    (src / "empty.txt").write_bytes(b"")
    os.utime(src / "नमस्ते & 100%.txt", (1e9, 1e9))

    def same():
        for p in src.rglob("*"):
            q = root / "copy" / p.relative_to(src)
            if p.is_file():
                assert hashlib.sha256(p.read_bytes()).digest() == hashlib.sha256(q.read_bytes()).digest(), q
        assert abs((root / "copy/नमस्ते & 100%.txt").stat().st_mtime - 1e9) < 3

    step("list root", lambda: os.listdir(root))
    step("new folder, then rename", lambda: ((root / "New folder").mkdir(), (root / "New folder").rename(root / "docs")))
    step("copy a folder in", lambda: shutil.copytree(src, root / "copy"))
    step("read back, same bytes and times", same)
    step("rename a file", lambda: (root / "copy/empty.txt").rename(root / "docs/moved.txt"))
    step("save over a file", lambda: (root / "docs/moved.txt").write_text("v2"))
    assert (root / "docs/moved.txt").read_text() == "v2"
    step("delete a folder tree", lambda: shutil.rmtree(root / "copy"))
    assert sorted(os.listdir(root)) == ["docs"], os.listdir(root)


async def main() -> None:
    place = sys.argv[1] if len(sys.argv) > 1 else Mount.default_place()
    mib = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        tmp = Path(d)
        _, key = new_header("x" * 12, n=2**14)
        v = DriveVault(MemoryStore(), Index(tmp / "index.db"), key, 4 * 2**20, workers=3)
        dav = DavServer(lambda: v, "/d/testtoken/tgvault")
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", dav.handle)
        seen = []

        @web.middleware
        async def trace(request, handler):
            resp = await handler(request)
            seen.append(f"{request.method} {request.path} -> {resp.status}")
            return resp
        app.middlewares.append(trace)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        m = Mount(tmp, f"http://127.0.0.1:{port}/d/testtoken/tgvault")
        print("mode:", m.best_mode)
        try:
            t = time.time()
            await m.start(place)
            print(f"mounted {m.label(place)} ({time.time() - t:.1f}s)")
            client = await asyncio.create_subprocess_exec(
                sys.executable, __file__, "--client", m.path(place), str(tmp), str(mib))
            try:
                assert await asyncio.wait_for(client.wait(), 60) == 0, "file operations failed"
            finally:
                if client.returncode is None:
                    client.kill()
            while await m.pending() or v.busy:
                await asyncio.sleep(0.2)
            assert await v.verify(deep=True) == []
            print("PASS")
        except BaseException:
            print("\n".join(seen[-40:]))
            raise
        finally:
            await m.stop()
            print("unmounted")
            await v.close()
            v.index.close()
            await runner.cleanup()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--client"]:
        use_drive(Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]))
    else:
        asyncio.run(main())
