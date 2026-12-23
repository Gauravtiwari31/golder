"""A file must never be lost because another device changed it first, or because an upload failed."""
import asyncio
import shutil
from datetime import timedelta

import pytest
import tgvault.dav as dav_mod
from fakes import MemoryStore
from test_drive import CHUNK, data_of, hk, names, reader_of, run, serve, slurp, v  # noqa: F401 (fixtures)

from tgvault.drive import DriveVault
from tgvault.index import Index
from tgvault.vault import Vault, VaultError


async def second(v, tmp_path):
    """Another device that has read the list, and does not look again by itself."""
    b = DriveVault(v.store, Index(tmp_path / "b.db"), v.key, CHUNK)
    assert await b.rebuild() == []
    return b


async def fresh(v, tmp_path):
    """What a new device finds: the truth in the channel."""
    new = DriveVault(v.store, Index(tmp_path / f"new{len(list(tmp_path.iterdir()))}.db"), v.key, CHUNK)
    assert await new.rebuild() == []
    assert await new.verify(deep=True) == []
    return new


# ------------------------------------------------------------------ two devices
def test_saving_over_a_file_that_was_renamed_elsewhere(v, tmp_path):
    async def go():
        await v.write("/notes.txt", reader_of(b"first"))
        b = await second(v, tmp_path)
        await v.rename("/notes.txt", "/old notes.txt")
        await b.write("/notes.txt", reader_of(b"second"))
        for x in (b, await fresh(v, tmp_path)):
            assert names(x) == ["notes.txt", "old notes.txt"]
            assert await slurp(x, "/old notes.txt") == b"first" and await slurp(x, "/notes.txt") == b"second"
    run(go())


def test_own_uploads_do_not_hide_the_rename(v, tmp_path):
    async def go():
        await v.write("/notes.txt", reader_of(b"first"))
        b = await second(v, tmp_path)
        await v.rename("/notes.txt", "/old.txt")
        await b.write("/other.txt", reader_of(b"other"))        # newer than the rename
        await b.write("/notes.txt", reader_of(b"second"))
        new = await fresh(v, tmp_path)
        assert names(new) == ["notes.txt", "old.txt", "other.txt"] and await slurp(new, "/old.txt") == b"first"
    run(go())


def test_deleting_a_file_that_was_renamed_elsewhere(v, tmp_path):
    async def go():
        await v.write("/a.txt", reader_of(b"keep me"))
        b = await second(v, tmp_path)
        await v.rename("/a.txt", "/b.txt")
        with pytest.raises(VaultError, match="another device"):
            await b.remove("/a.txt")
        assert names(b) == ["b.txt"]                            # and now it knows the new name
        assert await slurp(await fresh(v, tmp_path), "/b.txt") == b"keep me"
        await b.remove("/b.txt")
        assert names(await fresh(v, tmp_path)) == []
    run(go())


def test_deleting_a_folder_keeps_what_was_moved_out(v, tmp_path):
    async def go():
        await v.mkdir("/trip")
        await v.write("/trip/good.jpg", reader_of(b"good"))
        await v.write("/trip/bad.jpg", reader_of(b"bad"))
        await v.write("/trip/also bad.jpg", reader_of(b"bad"))
        b = await second(v, tmp_path)
        await v.rename("/trip/good.jpg", "/good.jpg")
        await v.rename("/trip/also bad.jpg", "/trip/worse.jpg")     # still inside: goes with the folder
        await v.write("/trip/new.jpg", reader_of(b"new"))           # the other device never saw it
        await b.remove("/trip")
        new = await fresh(v, tmp_path)
        assert names(new) == ["good.jpg", "trip/"] and names(new, "/trip") == ["new.jpg"]
    run(go())


def test_renaming_over_a_file_that_was_renamed_elsewhere(v, tmp_path):
    async def go():
        await v.write("/draft.txt", reader_of(b"draft"))
        await v.write("/final.txt", reader_of(b"final"))
        b = await second(v, tmp_path)
        await v.rename("/final.txt", "/final 1.txt")
        await b.rename("/draft.txt", "/final.txt")
        new = await fresh(v, tmp_path)
        assert await slurp(new, "/final.txt") == b"draft" and await slurp(new, "/final 1.txt") == b"final"
    run(go())


@pytest.mark.parametrize("how", ["renamed", "deleted"])
def test_a_file_is_not_replaced_by_one_that_is_gone(v, tmp_path, how):
    async def go():
        await v.write("/new.txt", reader_of(b"new"))
        await v.write("/doc.txt", reader_of(b"doc"))
        b = await second(v, tmp_path)
        await (v.rename("/new.txt", "/moved.txt") if how == "renamed" else v.remove("/new.txt"))
        with pytest.raises(VaultError, match="another device"):
            await b.rename("/new.txt", "/doc.txt")
        assert await slurp(await fresh(v, tmp_path), "/doc.txt") == b"doc"
    run(go())


def test_nothing_is_deleted_when_the_news_cannot_be_read(v, tmp_path):
    async def go():
        await v.write("/a.txt", reader_of(b"one"))
        b = await second(v, tmp_path)
        await v.rename("/a.txt", "/b.txt")
        real = v.store.scan

        async def broken(after=0):
            raise ConnectionError("no answer")
            yield
        v.store.scan = broken
        with pytest.raises(ConnectionError):
            await b.remove("/a.txt")
        await b.write("/a.txt", reader_of(b"two"))              # saving still works
        v.store.scan = real
        new = await fresh(v, tmp_path)
        assert await slurp(new, "/a.txt") == b"two" and await slurp(new, "/b.txt") == b"one"
    run(go())


def test_normal_replace_and_delete_leave_nothing_behind(v, tmp_path):
    async def go():
        b = await second(v, tmp_path)
        await v.write("/a", reader_of(b"1"))
        await v.write("/a", reader_of(b"2"))
        await b.rebuild()
        await v.set_mtime("/a", 1e9)                            # a newer commit for the same file
        await b.write("/a", reader_of(b"3"))
        assert names(b) == ["a"] and await b.gc(timedelta(0)) == []
        await b.remove("/a")
        assert await b.gc(timedelta(0)) == [] and not v.store.blobs
    run(go())


def test_only_the_news_is_read(v):
    async def go():
        await v.rebuild()
        for i in range(20):
            await v.write(f"/{i}", reader_of(b"x"))
        real, read = v.store.scan, []

        async def counted(after=0):
            async for e in real(after):
                read.append(e.msg_id)
                yield e
        v.store.scan = counted
        await v.remove("/1")
        first, read[:] = len(read), []
        await v.remove("/2")
        assert first == 40 and len(read) <= 2
    run(go())


def test_command_line_vault(tmp_path, hk):  # noqa: F811
    store, src = MemoryStore(), tmp_path / "src"
    src.write_bytes(b"first")
    a, b = (Vault(store, Index(tmp_path / f"{x}.db"), hk[1], CHUNK) for x in "ab")
    drive = DriveVault(store, a.index, hk[1], CHUNK)

    async def go():
        await a.put(src, "/f")
        await a.put(src, "/g")
        await b.rebuild()
        await drive.rename("/f", "/f old")
        await drive.rename("/g", "/g old")
        src.write_bytes(b"second")
        with pytest.raises(VaultError, match="another device"):
            await b.rm("/g")
        await b.put(src, "/f", force=True)
        await b.rebuild()
        assert [r["path"] for r in b.ls()] == ["/f", "/f old", "/g old"] and await b.verify(deep=True) == []
    run(go())


# ------------------------------------------------------------------ an upload that fails
def test_delete_after_a_failed_upload_keeps_the_older_version(v, monkeypatch):
    """rclone waits a second after a failed PUT and then sends DELETE for the same path."""
    async def go():
        async with serve(v) as (s, base):
            async def req(method, path, **kw):
                async with s.request(method, base + path, **kw) as r:
                    return r.status
            assert await req("PUT", "/my%20thesis.doc", data=b"version 1") == 201
            v.store.fail_after = v.store.blob_puts
            assert await req("PUT", "/my%20thesis.doc", data=b"version 2") == 503
            assert await req("DELETE", "/my%20thesis.doc") == 409
            assert await slurp(v, "/my thesis.doc") == b"version 1"
            v.store.fail_after = None
            assert await req("PUT", "/my%20thesis.doc", data=b"version 3") == 204     # the next try works
            assert await slurp(v, "/my thesis.doc") == b"version 3"
            assert await req("DELETE", "/my%20thesis.doc") == 204                     # and so does a real delete

            await req("PUT", "/b", data=b"1")
            v.store.fail_after = v.store.blob_puts
            assert await req("PUT", "/b", data=b"2") == 503
            monkeypatch.setattr(dav_mod, "CLEANUP_SECONDS", 0)
            assert await req("DELETE", "/b") == 204                                   # a while later: the user
    run(go())


def test_delete_while_the_upload_still_runs(v):
    """rclone gives up waiting, but the server is still busy with the upload."""
    async def go():
        async with serve(v) as (s, base):
            async with s.put(base + "/f", data=b"old") as r:
                assert r.status == 201
            gate, real = asyncio.Event(), v.store.put_blob

            async def slow(*args, **kw):
                await gate.wait()
                return await real(*args, **kw)
            v.store.put_blob = slow
            put = asyncio.create_task(s.put(base + "/f", data=b"new"))
            while not v.busy:
                await asyncio.sleep(0.01)
            async with s.delete(base + "/f") as r:
                assert r.status == 409
            assert await slurp(v, "/f") == b"old"
            gate.set()
            assert (await put).status == 204 and await slurp(v, "/f") == b"new"
    run(go())


def test_too_big_for_basic_mode_keeps_the_older_version(v):
    """Windows empties the file first, sends the content, and cleans up when that is refused."""
    async def go():
        async with serve(v, limit=2000) as (s, base):
            for data, status in ((b"small", 201), (b"", 204), (data_of(2001), 413)):
                async with s.put(base + "/f", data=data) as r:
                    assert r.status == status
            async with s.delete(base + "/f") as r:
                assert r.status == 409
            assert await slurp(v, "/f") == b"small"
    run(go())


def test_a_failed_save_does_not_leave_an_empty_file(v, monkeypatch):
    monkeypatch.setattr("tgvault.drive.BLANK_DELAY", 0.05)

    async def go():
        await v.write("/f", reader_of(b"old"))
        v.touch("/f")                                           # Windows: empty first, content a moment later
        v.store.fail_after = v.store.blob_puts
        with pytest.raises(ConnectionError):
            await v.write("/f", reader_of(b"new"), 3)
        v.store.fail_after = None
        await asyncio.sleep(0.2)
        await v.close()
        assert await slurp(v, "/f") == b"old"
    run(go())


def test_a_new_file_that_failed_can_be_cleaned_up(v):
    async def go():
        async with serve(v) as (s, base):
            async with s.put(base + "/f", data=b"") as r:
                assert r.status == 201
            v.store.fail_after = v.store.blob_puts
            async with s.put(base + "/f", data=b"new") as r:
                assert r.status == 503
            async with s.delete(base + "/f") as r:
                assert r.status == 204                          # there is no older version to protect
            assert names(v) == []
    run(go())


@pytest.mark.skipif(not shutil.which("rclone"), reason="rclone is not installed")
def test_with_the_real_rclone(v, tmp_path):
    async def go():
        async with serve(v) as (_, base):
            # The name must be longer than one letter: Windows reads "t:/f.txt" as a file on drive T.
            conf, src = tmp_path / "rclone.conf", tmp_path / "src.txt"
            conf.write_text(f"[golder-test]\ntype = webdav\nurl = {base}\nvendor = owncloud\n")

            async def copy(text):
                src.write_text(text)
                p = await asyncio.create_subprocess_exec(
                    shutil.which("rclone"), "copyto", str(src), "golder-test:/f.txt", "--config", str(conf), "--ignore-times",
                    "--retries", "1", "--low-level-retries", "1",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                out, _ = await asyncio.wait_for(p.communicate(), 60)
                return p.returncode, out.decode()
            code, out = await copy("version 1")
            assert code == 0, out
            v.store.fail_after = v.store.blob_puts
            code, out = await copy("version 2 is longer")
            assert code != 0, out
            assert v.stat("/f.txt"), out
            assert await slurp(v, "/f.txt") == b"version 1"
            v.store.fail_after = None
            code, out = await copy("version 3 is longer")
            assert code == 0 and await slurp(v, "/f.txt") == b"version 3 is longer", out
    run(go())
