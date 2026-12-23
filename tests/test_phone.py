"""The Android app's Python half, with a pretend Java side."""
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager

import pytest
from aiohttp import ClientSession
from fake_app import Account, session_for
from test_app import Client, to_drive

import tgvault.crypto as crypto
from tgvault import android, system
from tgvault import app as app_mod
from tgvault.phone import PhoneApp
from tgvault.system import Mount as ComputerMount

run = asyncio.run
BIN = getattr(os, "O_BINARY", 0)


class FakeNative:
    """Native.java, with a folder on this computer as the phone."""
    def __init__(self, root):
        self.root, self.calls, self.finished = root, [], []

    def seal(self, text): return text[::-1]
    def unseal(self, text): return text[::-1]
    def pick(self, folder): self.calls.append(("pick", folder))
    def busy(self, text): self.calls.append(("busy", text))
    def theme(self, name): self.calls.append(("theme", name))
    def back(self, on): self.calls.append(("back", on))
    def look(self, colors): self.calls.append(("look", json.loads(colors)))
    def watch(self): pass
    is_locked, lock_after, is_hidden, has_lock = False, -1, False, True
    def locked(self): return self.is_locked
    def lockAfter(self): return self.lock_after
    def hidden(self): return self.is_hidden
    def canLock(self): return self.has_lock
    def lock(self, after): self.lock_after = after
    def hide(self, on): self.is_hidden = on
    def release(self, uri): self.calls.append(("release", uri))
    def ended(self, title, text): self.calls.append(("ended", title, text))
    def shareMany(self, paths, mime): self.calls.append(("shareMany", json.loads(paths), mime))
    def view(self, path, mime): self.calls.append(("view", path, mime))
    def share(self, path, mime): self.calls.append(("share", path, mime))
    def shareText(self, text): self.calls.append(("shareText", text))
    def browse(self, address): self.calls.append(("browse", address))
    def game(self): self.calls.append(("game",))

    def describe(self, uri):
        p = self.root / uri
        return json.dumps({"name": p.name, "size": p.stat().st_size, "mtime": 1e9})

    def openRead(self, uri): return os.open(self.root / uri, os.O_RDONLY | BIN)

    def createDownload(self, name, mime, sub):
        (self.root / "Download" / sub).mkdir(parents=True, exist_ok=True)
        return str(self.root / "Download" / sub / name)

    def openWrite(self, uri): return os.open(uri, os.O_WRONLY | os.O_CREAT | BIN)

    def finishDownload(self, uri, ok):
        self.finished.append(ok)
        if not ok:
            os.unlink(uri)


@pytest.fixture(autouse=True)
def on_android(monkeypatch):
    for name in ("save_key", "load_key", "forget_key", "keep_local"):
        monkeypatch.setattr(system, name, getattr(android, name))
    monkeypatch.setattr(app_mod, "Mount", android.Mount)
    real = crypto.new_header
    monkeypatch.setattr(app_mod, "new_header", lambda pw: real(pw, n=2**14))


@asynccontextmanager
async def phone(root, account):
    (root / "files").mkdir(exist_ok=True)
    native = FakeNative(root)
    android.set_native(native)
    app = PhoneApp(root / "files", root / "cache", native, session_for(account))
    await app.serve()
    async with ClientSession() as http:
        yield Client(app, http), native
    await app.shutdown()


async def settled(c):
    for _ in range(300):
        s = await c.state()
        if not any(j["state"] in ("waiting", "running") for j in s["jobs"]):
            return s["jobs"]
        await asyncio.sleep(0.02)
    raise AssertionError(s["jobs"])


async def names(c, path="/"):
    return [e["name"] for e in (await c.post("list", path=path))["items"]]


def test_upload_browse_download(tmp_path):
    data = os.urandom(300_000)
    (tmp_path / "photo.jpg").write_bytes(data)
    (tmp_path / "empty.txt").write_bytes(b"")

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            s = await to_drive(c, account)
            assert s["phone"] and not s["drive"]["mounted"] and not s["drive"]["error"]
            async with c.http.get(c.app.url) as r:
                page = await r.text()
                assert 'id="files"' in page and "phone/files.js" in page and "this computer" not in page
            assert "error" not in await c.post("mkdir", path="/", name="Trip")
            assert "cannot" in (await c.post("mkdir", path="/", name="a/b"))["error"]
            await c.post("pick", path="/Trip")
            assert ("pick", "/Trip") in native.calls
            c.app.picked(["photo.jpg", "photo.jpg", "empty.txt", "missing.bin"], "/Trip", True)
            jobs = await settled(c)
            assert sorted(j["state"] for j in jobs) == ["done", "done", "done", "failed"] or \
                [j["name"] for j in jobs if j["state"] == "failed"] == ["File"]
            assert await names(c, "/Trip") == ["empty.txt", "photo (1).jpg", "photo.jpg"]       # nothing replaced
            assert (await c.post("list", path="/Trip"))["items"][2]["time"] == 1e9
            assert [e["path"] for e in (await c.post("search", text="PHOTO (")) ["items"]] == ["/Trip/photo (1).jpg"]
            await c.post("clear_jobs")

            await c.post("fetch", path="/Trip")                             # a whole folder
            await c.post("fetch", path="/Trip/photo.jpg", kind="open")
            await c.post("fetch", path="/Trip/photo.jpg", kind="share")
            assert all(j["state"] == "done" for j in await settled(c))
            assert (tmp_path / "Download/Trip/photo.jpg").read_bytes() == data
            assert (tmp_path / "Download/Trip/empty.txt").read_bytes() == b""
            view = next(x for x in native.calls if x[0] == "view")
            assert open(view[1], "rb").read() == data and view[2] == "image/jpeg"

            assert "already exists" in (await c.post("rename", path="/Trip/photo.jpg", name="empty.txt"))["error"]
            await c.post("rename", path="/Trip", name="Goa")
            await c.post("remove", path="/Goa/empty.txt")
            assert (await c.post("list", path="/Trip"))["path"] == "/"      # gone: falls back to what exists
            assert await names(c, "/Goa") == ["photo (1).jpg", "photo.jpg"]
            await asyncio.sleep(1.2)
            assert c.app.said == ""                                         # Android may put the app to sleep
        async with phone(tmp_path, account) as (c, native):                 # opened again: key comes from the Keystore
            await c.until("ready")
            assert await names(c) == ["Goa"] and not (tmp_path / "cache/open").exists()
            assert not await c.post("logout")
            assert (await c.until("login"))["stage"] == "login" and not (tmp_path / "files/key.bin").exists()
    run(go())


def test_damaged_file_is_never_saved(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"x" * 5000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            await to_drive(c, account)
            c.app.picked(["a.bin"], "/", False)
            await settled(c)
            mid, blob = next(iter(account.store.blobs.items()))
            account.store.blobs[mid] = blob[:-1] + bytes([blob[-1] ^ 1])
            await c.post("clear_jobs")
            for kind in ("down", "open"):
                await c.post("fetch", path="/a.bin", kind=kind)
            assert all("authentication" in j["error"] for j in await settled(c))
            assert native.finished == [False] and not (tmp_path / "Download/a.bin").exists()
            assert not any(x[0] == "view" for x in native.calls)
    run(go())


def test_uploads_continue_after_android_killed_the_app(tmp_path):
    for i in range(3):
        (tmp_path / f"v{i}.mp4").write_bytes(os.urandom(50_000))

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            account.store.mib_per_second = 0.05
            c.app.picked([f"v{i}.mp4" for i in range(3)], "/", True)
            await asyncio.sleep(0.2)
            assert "still being" in (await c.post("logout"))["error"]
        account.store.mib_per_second = 0
        async with phone(tmp_path, account) as (c, _):
            await c.until("ready")
            await settled(c)
            assert await names(c) == ["v0.mp4", "v1.mp4", "v2.mp4"]
            c.app.native.calls.clear()
            account.store.mib_per_second = 0.01
            c.app.picked(["v0.mp4"], "/", True)
            await asyncio.sleep(1.3)
            await c.post("cancel", id=(await c.state())["jobs"][0]["id"])
            await asyncio.sleep(1.3)
            said = [x[1] for x in c.app.native.calls if x[0] == "busy"]
            assert json.loads(said[0])["title"] == "Uploading v0.mp4" and said[-1] == ""    # it came and went
            assert [j["state"] for j in (await c.state())["jobs"]] == ["done"] * 3 and len(await names(c)) == 3
    run(go())


def test_phone_and_computer_share_one_vault(tmp_path, monkeypatch):
    from contextlib import AsyncExitStack

    from test_app import running
    (tmp_path / "from phone.txt").write_bytes(b"phone")
    (tmp_path / "pc").mkdir()

    async def go():
        account = Account()
        async with AsyncExitStack() as stack:
            c, _ = await stack.enter_async_context(phone(tmp_path, account))
            await to_drive(c, account)
            c.app.picked(["from phone.txt"], "/", False)
            await settled(c)
            pc = await stack.enter_async_context(running(tmp_path / "pc", account))
            await pc.post("keys", api_id="1234567", api_hash="a" * 32)
            assert not (await pc.until("passphrase"))["newVault"]
            await pc.post("passphrase", passphrase="correct horse battery")
            assert (await pc.until("ready"))["files"] == 1                  # the phone's file is on the computer
            async with pc.http.put(f"{pc.app.mount.url}/from%20pc.txt", data=b"pc") as r:
                assert r.status == 201
            await c.post("refresh")
            await c.until("ready")
            assert await names(c) == ["from pc.txt", "from phone.txt"]      # and the other way round
    run(go())


def test_daily_limit_pauses_between_files(tmp_path, monkeypatch):
    from tgvault import phone_jobs
    monkeypatch.setattr(phone_jobs, "GB", 1000)                             # so 10 "GB" are 10 kB
    for i in range(3):
        (tmp_path / f"{i}.bin").write_bytes(bytes(6000))

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            await c.post("limit", gb=10)
            c.app.picked([f"{i}.bin" for i in range(3)], "/", True)
            for _ in range(200):
                if (s := await c.state())["pausedUntil"]:
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)                                        # and it stays like this
            s = await c.state()
            assert len(await names(c)) == 2 and s["pausedUntil"] > s["jobs"][0]["done"]     # never cut inside a file
            assert [j["state"] for j in s["jobs"]].count("waiting") == 1
        async with phone(tmp_path, account) as (c, _):                      # a restart does not forget the limit
            await c.until("ready")
            await asyncio.sleep(0.3)
            assert len(await names(c)) == 2
            c.app.sent = [[t - 86400, n] for t, n in c.app.sent]            # the next day
            c.app.ring()
            await settled(c)
            assert len(await names(c)) == 3
    run(go())


async def open_demo(c):
    assert (await c.state())["demoOffer"]
    assert not await c.post("demo")
    s = await c.until("passphrase")
    assert s["demo"] and s["newVault"] and "Nothing is sent to Telegram" in s["notice"]
    assert not await c.post("passphrase", passphrase="only for the demo", repeat="only for the demo", remember=True)
    return await c.until("ready")


def test_demo_needs_no_account_and_leaves_nothing_behind(tmp_path):
    data = os.urandom(300_000)
    (tmp_path / "photo.jpg").write_bytes(data)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            s = await open_demo(c)
            assert s["account"] == "Demo" and "demo" in s["notice"] and not s["demoOffer"]
            assert await names(c) == ["Welcome.txt"]
            assert not await c.post("limit", gb=10)
            c.app.picked(["photo.jpg"], "/", True)
            assert [j["state"] for j in await settled(c)] == ["done"]
            await c.post("fetch", path="/photo.jpg")
            await settled(c)
            assert (tmp_path / "Download" / "photo.jpg").read_bytes() == data
            stored = [p.read_bytes() for p in (tmp_path / "files" / "demo" / "pieces").iterdir()]
            assert stored and not any(data[:1000] in b for b in stored)         # encrypted, like in the real app
            assert [p.name for p in (tmp_path / "files").iterdir()] == ["demo"]  # nothing next to the real data
            assert not account.store.msgs

            assert not await c.post("logout")
            s = await c.state()
            assert s["stage"] == "setup" and s["demoOffer"] and not s["demo"] and not s["notice"]
            assert not (tmp_path / "files" / "demo").exists()

            s = await to_drive(c, account)                                      # a real account starts clean
            assert s["files"] == 0 and s["limit"] == 20 and s["sentToday"] == 0 and not s["jobs"] and not s["demo"]
            assert (await c.post("demo"))["error"]
    run(go())


def test_demo_goes_on_after_android_stopped_the_app(tmp_path):
    """It happens on phones with little memory while the file picker is open. The chosen file belongs to the demo."""
    for name in ("photo.jpg", "early.jpg"):
        (tmp_path / name).write_bytes(name.encode() * 500)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            c.app.picked(["early.jpg"], "/", True)                              # shared before there was an account
            await open_demo(c)
            assert not (await c.state())["jobs"]
            c.app.pumps[0].cancel()
            c.app.picked(["photo.jpg"], "/", True)
        (tmp_path / "files" / "demo" / "pieces" / "99.json").write_text("[\"tg")   # stopped while it was writing
        async with phone(tmp_path, account) as (c, native):
            s = await c.until("ready")
            assert s["demo"] and "Nothing is sent to Telegram" in s["notice"]
            assert [j["state"] for j in await settled(c)] == ["done"]
            assert sorted(await names(c)) == ["Welcome.txt", "photo.jpg"]
            await c.post("fetch", path="/photo.jpg")
            await settled(c)
            assert (tmp_path / "Download" / "photo.jpg").read_bytes() == b"photo.jpg" * 500
            assert not await c.post("logout")
            assert (await c.state())["demoOffer"]
            await to_drive(c, account)
            await settled(c)
            assert await names(c) == ["early.jpg"]                              # and only this one
    run(go())


def test_demo_has_limited_room(tmp_path, monkeypatch):
    monkeypatch.setattr("tgvault.demo.ROOM", 100_000)
    (tmp_path / "big.bin").write_bytes(os.urandom(200_000))

    async def go():
        async with phone(tmp_path, Account()) as (c, native):
            await open_demo(c)
            c.app.picked(["big.bin"], "/", True)
            job = (await settled(c))[0]
            assert job["state"] == "failed" and "The demo has room for" in job["error"]
            assert await names(c) == ["Welcome.txt"]
    run(go())


def test_links_to_the_computer_version_and_the_game(tmp_path):
    async def go():
        async with phone(tmp_path, Account()) as (c, native):
            for what in ("pc_share", "pc_open", "game"):
                assert not await c.post(what)
            text, address = dict(x for x in native.calls if x[0] in ("shareText", "browse")).values()
            assert "/releases/latest/download/Golder.exe" in text and "SETUP.md#2b-install-on-macos" in text
            assert address.startswith("https://github.com/Gauravtiwari31/golder") and ("game",) in native.calls
            native.is_locked = True
            await c.post("game", status=403)
            native.is_locked = False
    run(go())
