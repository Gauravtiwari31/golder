"""The live-drive layer and the WebDAV server, on MemoryStore (no Telegram)."""
import asyncio
import inspect
import random
from contextlib import asynccontextmanager
from datetime import timedelta
from xml.etree import ElementTree as ET

import pytest
from aiohttp import ClientSession, web
from fakes import MemoryStore

import tgvault.drive as drive_mod
from tgvault.crypto import new_header
from tgvault.dav import DavServer
from tgvault.drive import DriveVault
from tgvault.index import Index
from tgvault.vault import VaultError, header_record

CHUNK = 1024
run = asyncio.run


@pytest.fixture(scope="module")
def hk():
    return new_header("correct horse battery", n=2**14)


@pytest.fixture
def v(tmp_path, hk):
    header, key = hk
    store = MemoryStore()
    run(store.put_text(header_record(header)))
    return DriveVault(store, Index(tmp_path / "index.db"), key, CHUNK, workers=3)


def data_of(size, seed=0):
    return random.Random(seed).randbytes(size)


def reader_of(data, fail_at=None):
    pos = 0

    async def read(n):
        nonlocal pos
        await asyncio.sleep(0)
        if fail_at is not None and pos >= fail_at:
            raise ConnectionError("client went away")
        out = data[pos:pos + n]
        pos += len(out)
        return out
    return read


async def slurp(v, path, start=0, end=None):
    return b"".join([bytes(p) async for p in v.read(v.stat(path).row, start, end)])


def names(v, path="/"):
    return [n.name + ("/" if n.is_dir else "") for n in v.children(path)]


# ------------------------------------------------------------------ DriveVault
@pytest.mark.parametrize("size", [0, 1, CHUNK - 1, CHUNK, CHUNK + 1, 9 * CHUNK + 5])
@pytest.mark.parametrize("known", [True, False])
def test_stream_roundtrip(v, size, known):
    data = data_of(size)

    async def go():
        await v.write("/f.bin", reader_of(data), size if known else None, mtime=1e9)
        assert await slurp(v, "/f.bin") == data
        assert v.stat("/f.bin").mtime == 1e9
        assert await v.verify(deep=True) == []
        assert v.up_slots._value == v.workers                   # no slot leaked
    run(go())


def test_range_reads(v):
    data = data_of(5 * CHUNK + 100)

    async def go():
        await v.write("/f", reader_of(data))
        rnd = random.Random(1)
        for _ in range(60):
            a, b = sorted(rnd.randrange(len(data) + 50) for _ in range(2))
            assert await slurp(v, "/f", a, b) == data[a:b]
        assert len(v.cache) <= drive_mod.CACHE_CHUNKS
    run(go())


@pytest.mark.parametrize("how", ["client", "telegram", "short"])
def test_failed_upload_leaves_nothing(v, how):
    data = data_of(8 * CHUNK)

    async def go():
        await v.write("/f", reader_of(b"old"))
        before = len(v.store.msgs)
        if how == "telegram":
            v.store.fail_after = v.store.blob_puts + 3
        with pytest.raises((ConnectionError, VaultError)):
            await v.write("/f", reader_of(data, 4 * CHUNK if how == "client" else None),
                          len(data) + (how == "short"))
        await v.close()
        assert await slurp(v, "/f") == b"old"                   # the old file is untouched
        assert len(v.store.msgs) == before                      # chunks cleaned up
        assert v.up_slots._value == v.workers
        assert v.transfers[-1].state == "failed"
    run(go())


def test_lost_commit_reply_never_loses_the_file(v, tmp_path):
    """The commit reached Telegram but the reply did not: chunks must stay, rebuild finds the file."""
    real = v.store.put_text

    async def lossy(text):
        await real(text)
        raise ConnectionError("reply lost")

    async def go():
        v.store.put_text = lossy
        with pytest.raises(ConnectionError):
            await v.write("/f", reader_of(b"hello"))
        v.store.put_text = real
        await v.close()
        assert await v.rebuild() == []
        assert await slurp(v, "/f") == b"hello"
    run(go())


def test_overwrite_and_gc_clean(v):
    async def go():
        await v.write("/f", reader_of(data_of(3000)))
        await v.write("/f", reader_of(b"new"))
        assert await slurp(v, "/f") == b"new" and names(v) == ["f"]
        assert await v.gc(timedelta(0)) == []
    run(go())


def test_folders_rename_delete_survive_rebuild(v, tmp_path):
    async def go():
        await v.mkdir("/a")
        await v.mkdir("/a/empty")
        await v.write("/a/x.txt", reader_of(b"x"), mtime=1e9)
        await v.write("/a/empty/deep.bin", reader_of(data_of(3000)))
        puts = v.store.blob_puts
        await v.rename("/a", "/b")                              # folder
        await v.rename("/b/x.txt", "/b/y.txt")                  # file
        assert v.store.blob_puts == puts                        # no data uploaded again
        await v.remove("/b/empty/deep.bin")
        assert names(v) == ["b/"] and names(v, "/b") == ["empty/", "y.txt"] and names(v, "/b/empty") == []

        pc2 = DriveVault(v.store, Index(tmp_path / "pc2.db"), v.key, CHUNK)     # another computer
        assert await pc2.rebuild() == []
        assert names(pc2) == ["b/"] and names(pc2, "/b") == ["empty/", "y.txt"]
        assert await slurp(pc2, "/b/y.txt") == b"x" and pc2.stat("/b/y.txt").mtime == 1e9
        assert await pc2.gc(timedelta(0)) == []                 # nothing leaked
        await pc2.remove("/b")
        assert names(pc2) == []
    run(go())


def test_rename_rules(v):
    async def go():
        await v.mkdir("/d")
        await v.write("/d/f", reader_of(b"1"))
        await v.write("/g", reader_of(b"2"))
        for src, dst in [("/d", "/d/in"), ("/d", "/g"), ("/g", "/d"), ("/nope", "/z"), ("/g", "/no/z")]:
            with pytest.raises(VaultError):
                await v.rename(src, dst)
        await v.rename("/g", "/d/f")                            # file over file replaces it
        assert await slurp(v, "/d/f") == b"2" and names(v) == ["d/"]
        with pytest.raises(VaultError):
            await v.remove("/")
    run(go())


def test_rename_crash_keeps_one_good_copy(v):
    """Power cut after the new commit, before the old one is deleted: newest commit wins."""
    async def go():
        await v.write("/old", reader_of(b"data"))

        async def crash(ids):
            raise ConnectionError("power cut")
        real, v.store.delete = v.store.delete, crash
        await v.rename("/old", "/new")
        v.store.delete = real
        assert await v.rebuild() == []
        assert names(v) == ["new"] and await slurp(v, "/new") == b"data"
        assert len(await v.gc(timedelta(0), delete=True)) == 1  # the stale commit record
    run(go())


def test_last_file_deleted_keeps_folder(v):
    async def go():
        await v.write("/f", reader_of(b"1"))
        v.index.db.execute("UPDATE files SET path = '/cli/f'")  # folder made by the CLI: no marker
        v.index.db.commit()
        await v.remove("/cli/f")
        assert names(v) == ["cli/"]
    run(go())


def test_blank_files(v, monkeypatch):
    monkeypatch.setattr(drive_mod, "BLANK_DELAY", 0.05)

    async def go():
        puts = v.store.blob_puts
        v.touch("/new.txt", 1e9)
        assert names(v) == ["new.txt"] and v.stat("/new.txt").size == 0
        await v.write("/new.txt", reader_of(b"content"))        # content arrives in time: one upload
        assert v.store.blob_puts == puts + 1 and v.stat("/new.txt").mtime == 1e9
        v.touch("/stays.txt")
        await v.rename("/stays.txt", "/renamed.txt")
        await asyncio.sleep(0.3)                                # no content: saved as an empty file
        assert not v.blanks and v.stat("/renamed.txt").row["size"] == 0
        v.touch("/quit.txt")
        await v.close()                                         # quitting saves it too
        assert v.index.latest("/quit.txt")
        v.touch("/gone.txt")
        await v.remove("/gone.txt")
        await asyncio.sleep(0.1)
        assert names(v) == ["new.txt", "quit.txt", "renamed.txt"]
    run(go())


def test_rebuild_waits_for_commits(v):
    """A rebuild running next to uploads must not forget the files they commit."""
    real = v.store.scan

    async def slow_scan():                                      # like Telegram: pages, read a while ago
        page = [e async for e in real()]
        await asyncio.sleep(0.7)                                # longer than the uploads below take
        for e in page:
            yield e

    async def go():
        v.store.scan = slow_scan
        await asyncio.gather(v.rebuild(),
                             *[v.write(f"/{i}", reader_of(data_of(2000, i))) for i in range(6)])
        assert len(names(v)) == 6
    run(go())


def test_progress_moves_inside_a_chunk(v):
    """One big chunk on slow internet must not sit at 0%."""
    from telethon import TelegramClient
    assert "progress_callback" in inspect.signature(TelegramClient.upload_file).parameters
    seen, real = [], v.store.put_blob

    async def slow(data, name, caption, progress=None):
        for part in (0.25, 0.5, 1):
            progress(int(len(data) * part), len(data))
            seen.append(v.transfers[-1].done)
        return await real(data, name, caption)
    v.store.put_blob = slow
    run(v.write("/f", reader_of(data_of(1000)), 1000))
    assert 0 < seen[0] < seen[1] < seen[2] == 1000 == v.transfers[-1].done      # not more than the file


# ------------------------------------------------------------------ WebDAV
@asynccontextmanager
async def serve(v, limit=None, nfc=False):
    dav = DavServer(lambda: v, "/d/tok/tgvault", lambda: limit, nfc)
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", dav.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/d/tok/tgvault"
    async with ClientSession() as s:
        yield s, base
    await runner.cleanup()


async def listing(s, url):
    async with s.request("PROPFIND", url, headers={"Depth": "1"}) as r:
        assert r.status == 207
        root = ET.fromstring(await r.read())
    return {x.findtext("{DAV:}href"): x.findtext(".//{DAV:}getcontentlength") for x in root}


def test_dav_like_windows_explorer(v):
    """The request sequence Explorer sends for: new folder, rename it, copy a file in, read, delete."""
    data = data_of(4 * CHUNK + 7)

    async def go():
        async with serve(v) as (s, base):
            async def req(method, path, status, **kw):
                async with s.request(method, base + path, **kw) as r:
                    assert r.status == status, (method, path, r.status, await r.text())
                    return r, await r.read()

            await req("OPTIONS", "/", 200)
            await req("PROPFIND", "/", 207, headers={"Depth": "0"})
            await req("MKCOL", "/New%20folder", 201)
            await req("MKCOL", "/New%20folder", 405)
            await req("MOVE", "/New%20folder", 201,
                      headers={"Destination": base + "/%E0%A4%AB%E0%A5%8B%E0%A4%9F%E0%A5%8B", "Overwrite": "F"})
            d = "/%E0%A4%AB%E0%A5%8B%E0%A4%9F%E0%A5%8B"
            f = d + "/a%20%26%20b%25.jpg"
            await req("PROPFIND", f, 404, headers={"Depth": "0"})
            await req("PUT", f, 201, data=b"")
            r, _ = await req("LOCK", f, 200, data=b"<x/>")
            assert r.headers["Lock-Token"].startswith("<opaquelocktoken:")
            patch = ('<D:propertyupdate xmlns:D="DAV:" xmlns:Z="urn:schemas-microsoft-com:"><D:set><D:prop>'
                     '<Z:Win32LastModifiedTime>Sun, 09 Sep 2001 01:46:40 GMT</Z:Win32LastModifiedTime>'
                     '</D:prop></D:set></D:propertyupdate>')
            await req("PUT", f, 204, data=data)
            await req("PROPPATCH", f, 207, data=patch)
            await req("UNLOCK", f, 204)
            assert v.store.blob_puts == 1 + 5                   # folder marker + 5 chunks, no empty upload
            assert v.stat("/फोटो/a & b%.jpg").mtime == 1e9
            assert (await listing(s, base + d + "/"))["/d/tok/tgvault" + f.replace("%26", "%26")] == str(len(data))

            r, body = await req("GET", f, 200)
            assert body == data and r.headers["Content-Type"] == "image/jpeg"
            for spec, want in [("bytes=0-0", data[:1]), ("bytes=1000-3000", data[1000:3001]),
                               ("bytes=4000-", data[4000:]), ("bytes=-5", data[-5:])]:
                r, body = await req("GET", f, 206, headers={"Range": spec})
                assert body == want
            await req("GET", f, 416, headers={"Range": "bytes=999999-"})
            r, body = await req("HEAD", f, 200)
            assert r.headers["Content-Length"] == str(len(data)) and body == b""

            await req("COPY", f, 201, headers={"Destination": base + "/copy.jpg"})
            assert (await req("GET", "/copy.jpg", 200))[1] == data
            await req("MOVE", f, 412, headers={"Destination": base + "/copy.jpg", "Overwrite": "F"})
            await req("MOVE", f, 204, headers={"Destination": base + "/copy.jpg"})
            await req("PUT", "/no/such/dir.txt", 409, data=b"x")
            await req("DELETE", d, 204)
            await req("DELETE", d, 404)
            assert list(await listing(s, base + "/")) == ["/d/tok/tgvault/", "/d/tok/tgvault/copy.jpg"]
            assert await v.verify(deep=True) == [] and await v.gc(timedelta(0)) == []
    run(go())


def test_dav_refuses_files_the_drive_cannot_read_back(v):
    async def go():
        async with serve(v, limit=2000) as (s, base):
            async with s.put(base + "/big", data=b"") as r:     # Windows first makes an empty file
                assert r.status == 201
            async with s.put(base + "/big", data=data_of(2001)) as r:
                assert r.status == 413
            async with s.put(base + "/ok", data=data_of(2000)) as r:
                assert r.status == 201
            assert names(v) == ["ok"] and not v.blanks
            assert [(t.path, t.state) for t in v.transfers] == [("/big", "failed"), ("/ok", "done")]
    run(go())


def finder(path):
    name = path.rsplit("/", 1)[-1]
    return name == ".DS_Store" or name.startswith("._")


def test_finder_files_stay_in_memory(v):
    """What Finder does when it copies a photo: the photo, plus ._photo with its tags, plus .DS_Store."""
    v.keep_local = finder

    async def go():
        async with serve(v) as (s, base):
            async def req(method, path, status, **kw):
                async with s.request(method, base + path, **kw) as r:
                    assert r.status == status, (method, path, r.status, await r.text())
                    return await r.read()
            await req("MKCOL", "/in", 201)
            await req("PUT", "/in/a.jpg", 201, data=b"photo")
            sent = len(v.store.msgs)
            await req("PUT", "/in/._a.jpg", 201, data=b"")
            await req("PUT", "/in/._a.jpg", 204, data=b"tags and colours")
            await req("PUT", "/in/.DS_Store", 201, data=b"positions")
            assert len(v.store.msgs) == sent                    # nothing went to Telegram
            assert len(await listing(s, base + "/in/")) == 4    # but the drive shows them, as Finder expects
            assert await req("GET", "/in/._a.jpg", 200) == b"tags and colours"
            assert await req("GET", "/in/._a.jpg", 206, headers={"Range": "bytes=5-7"}) == b"and"
            await req("MOVE", "/in/._a.jpg", 201, headers={"Destination": base + "/in/._b.jpg"})
            await req("MOVE", "/in", 201, headers={"Destination": base + "/out"})
            assert await req("GET", "/out/._b.jpg", 200) == b"tags and colours"
            await req("PROPFIND", "/in/._b.jpg", 404, headers={"Depth": "0"})
            await req("COPY", "/out/._b.jpg", 201, headers={"Destination": base + "/plain.txt"})
            await req("MOVE", "/out/._b.jpg", 201, headers={"Destination": base + "/real.txt"})
            assert v.index.latest("/plain.txt") and v.index.latest("/real.txt")     # normal names are kept
            await req("DELETE", "/out/.DS_Store", 204)
            await req("DELETE", "/out", 204)
            assert not v.local and names(v) == ["plain.txt", "real.txt"]
            big = data_of(drive_mod.LOCAL_MAX + 1)              # not a small helper file: real data
            await req("PUT", "/._movie", 201, data=big)
            assert v.index.latest("/._movie")["size"] == len(big) and not v.local
    run(go())


def test_accents_from_a_mac(v):
    """macOS may send e + accent. The same file must be found under both spellings, and listed once."""
    composed, split = "/caf%C3%A9.txt", "/cafe%CC%81.txt"

    async def go():
        async with serve(v, nfc=True) as (s, base):
            async def req(method, path, status, **kw):
                async with s.request(method, base + path, **kw) as r:
                    assert r.status == status, (method, path, r.status)
                    return await r.read()
            await req("PUT", split, 201, data=b"1")
            await req("PUT", composed, 204, data=b"22")
            assert names(v) == ["caf\u00e9.txt"] and await req("GET", split, 200) == b"22"
            await v.write("/cafe\u0301-old.txt", reader_of(b"3"))       # stored split by someone else
            assert await req("GET", "/cafe%CC%81-old.txt", 200) == b"3"
    run(go())


def test_drive_reports_its_own_size(v):
    async def go():
        async with serve(v) as (s, base):
            async with s.put(base + "/f", data=data_of(3000)) as r:
                assert r.status == 201
            async with s.request("PROPFIND", base + "/", headers={"Depth": "0"}) as r:
                root = ET.fromstring(await r.read())
            used, free = (int(root.findtext(f".//{{DAV:}}quota-{x}-bytes")) for x in ("used", "available"))
            assert used == 3000 and used + free == 2**50
    run(go())


def test_dav_errors(v):
    async def go():
        async with serve(v) as (s, base):
            root = base.rsplit("/d/", 1)[0]
            for path in ("/", "/d/wrong/tgvault/", "/d/tok/tgvaultX"):
                async with s.request("PROPFIND", root + path, headers={"Depth": "0"}) as r:
                    assert r.status == 404                      # no token, no files
            async with s.put(base + "/f", data=data_of(3000)) as r:
                assert r.status == 201
            chunk = v.index.chunks(v.stat("/f").fid)[0]
            v.cache.clear()
            blob = bytearray(v.store.blobs[chunk["msg_id"]])
            blob[50] ^= 1
            v.store.blobs[chunk["msg_id"]] = bytes(blob)
            async with s.get(base + "/f") as r:                 # tampered data is an error, not a file
                assert r.status == 409 and "authentication" in await r.text()
            v.store.fail_after = 0
            async with s.put(base + "/g", data=data_of(3000)) as r:
                assert r.status == 503
    run(go())
