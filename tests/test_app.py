"""The app's stages, driven through the same local API the window uses."""
import asyncio
import subprocess
import sys
import time
from contextlib import asynccontextmanager

import pytest
from aiohttp import ClientSession
from fake_app import GOOD_HASH, Account, session_for

import tgvault.crypto as crypto
from tgvault import app as app_mod
from tgvault.app import App
from tgvault import system
from tgvault.mount import MountError
from tgvault.system import Mount

run = asyncio.run
PASS = "correct horse battery"
WINDOWS = sys.platform == "win32"
BUSY = "E"              # the place the fake mount refuses; the app never picks it by itself


@pytest.fixture(autouse=True)
def no_real_drive(monkeypatch):
    """Everything except the actual `net use` / rclone call. check_mount.py covers that part."""
    async def start(self, place):
        if place == BUSY:
            raise MountError("E: is already in use, choose another letter")
        self.place, self.mode = place, "basic"

    async def stop(self):
        self.mode = None
    monkeypatch.setattr(Mount, "start", start)
    monkeypatch.setattr(Mount, "stop", stop)
    monkeypatch.setattr(Mount, "alive", property(lambda self: self.mode is not None))
    monkeypatch.setattr(Mount, "file_limit", None)
    monkeypatch.setattr(Mount, "best_mode", "full")
    if not WINDOWS:                                             # no Keychain prompts; test_mac.py covers it
        monkeypatch.setattr(Mount, "check", staticmethod(lambda place: None))
        monkeypatch.setattr(system, "save_key", lambda home, key: (home / "key").write_bytes(key) and None)
        monkeypatch.setattr(system, "load_key", lambda home: (home / "key").read_bytes())
        monkeypatch.setattr(system, "forget_key", lambda home: (home / "key").unlink(missing_ok=True))
    real = crypto.new_header
    monkeypatch.setattr(app_mod, "new_header", lambda pw: real(pw, n=2**14))


class Client:
    def __init__(self, app, http):
        self.app, self.http = app, http

    async def state(self):
        async with self.http.get(self.app.url + "api/state") as r:
            return await r.json()

    async def post(self, action, status=200, **body):
        async with self.http.post(f"{self.app.url}api/{action}", json=body) as r:
            assert r.status == status
            return await r.json() if status == 200 else None

    async def until(self, stage):
        for _ in range(200):
            s = await self.state()
            if s["stage"] == stage and not s.get("syncing") and not s.get("drive", {}).get("mounting"):
                return s
            await asyncio.sleep(0.02)
        raise AssertionError(f"still {s['stage']} ({s['error']}), wanted {stage}")


@asynccontextmanager
async def running(home, account):
    app = App(home, session_for(account))
    await app.serve()
    async with ClientSession() as http:
        yield Client(app, http)
    await app.shutdown()


async def to_drive(c, account):
    """First run: keys, QR, two-step password, new passphrase."""
    await c.post("keys", api_id="1234567", api_hash=GOOD_HASH)
    await c.until("login")
    account.scanned.set()
    await c.until("password")
    await c.post("password", password="two-step")
    s = await c.until("passphrase")
    assert s["newVault"]
    await c.post("passphrase", passphrase=PASS, repeat=PASS, remember=True)
    return await c.until("ready")


def test_first_run_then_restart(tmp_path):
    async def go():
        account = Account()
        async with running(tmp_path, account) as c:
            assert (await c.state())["stage"] == "setup"
            s = await to_drive(c, account)
            assert s["drive"]["mounted"] and s["account"] == "Test Account"
            place = s["drive"]["place"]
            url = f"{c.app.mount.url}/hello.txt"
            async with c.http.put(url, data=b"hello") as r:
                assert r.status == 201
            s = await c.state()
            assert (s["files"], s["bytes"]) == (1, 5) and s["transfers"][0]["state"] == "done"
        async with running(tmp_path, account) as c:             # next start: no questions asked
            s = await c.until("ready")
            assert s["drive"]["mounted"] and s["files"] == 1 and s["drive"]["place"] == place
            async with c.http.get(f"{c.app.mount.url}/hello.txt") as r:
                assert await r.read() == b"hello"
    run(go())


def test_second_computer_and_wrong_passphrase(tmp_path):
    async def go():
        account = Account()
        pc1, pc2 = tmp_path / "pc1", tmp_path / "pc2"
        pc1.mkdir(), pc2.mkdir()
        async with running(pc1, account) as c:
            await to_drive(c, account)
            async with c.http.put(f"{c.app.mount.url}/a.txt", data=b"from pc1") as r:
                assert r.status == 201
        async with running(pc2, account) as c:
            await c.post("keys", api_id="1234567", api_hash=GOOD_HASH)
            assert not (await c.until("passphrase"))["newVault"]
            r = await c.post("passphrase", passphrase="something else")
            assert "does not open" in r["error"] and (await c.state())["stage"] == "passphrase"
            await c.post("passphrase", passphrase=PASS)
            assert (await c.until("ready"))["files"] == 1
            with pytest.raises(OSError):                        # "remember" was off
                system.load_key(pc2)
            async with c.http.get(f"{c.app.mount.url}/a.txt") as r:
                assert await r.read() == b"from pc1"
    run(go())


def test_phone_login_and_mistakes(tmp_path):
    async def go():
        account = Account()
        async with running(tmp_path, account) as c:
            for api_id, api_hash in [("12x", GOOD_HASH), ("123", "short"), ("0", GOOD_HASH), ("", "")]:
                assert "error" in await c.post("keys", api_id=api_id, api_hash=api_hash)
            assert not (tmp_path / "config.toml").exists()
            await c.post("keys", api_id="123", api_hash="b" * 32)       # well-formed but refused by Telegram
            await asyncio.sleep(0.05)
            s = await c.until("setup")
            assert "did not accept" in s["error"] and s["apiId"] == 123
            await c.post("keys", api_id=" 1234567 ", api_hash=f" {GOOD_HASH.upper()}\n")
            assert (await c.until("login"))["qr"].startswith("data:image/svg+xml")
            assert "country code" in (await c.post("phone", phone="98765 43210"))["error"]
            assert "no Telegram account" in (await c.post("phone", phone="+91 11111 11111"))["error"]
            assert not (await c.state())["codeSent"]
            await c.post("phone", phone="+91 00000-00000")
            assert (await c.state())["codeSent"]
            assert "not right" in (await c.post("code", code="999"))["error"]
            await c.post("code", code="12 345")
            await c.until("password")
            assert "two-step" in (await c.post("password", password="no"))["error"]
            await c.post("password", password="two-step")
            await c.until("passphrase")
            assert "12 characters" in (await c.post("passphrase", passphrase="short", repeat="short"))["error"]
            assert "not the same" in (await c.post("passphrase", passphrase=PASS, repeat=PASS + "x"))["error"]
            assert not account.store.msgs                               # nothing created by mistakes
    run(go())


def test_drive_buttons_and_logout(tmp_path):
    async def go():
        account = Account()
        async with running(tmp_path, account) as c:
            await to_drive(c, account)
            await c.post("unmount")
            assert not (await c.state())["drive"]["mounted"]
            assert "already in use" in (await c.post("mount", place=BUSY))["error"]
            if WINDOWS:
                assert "letter" in (await c.post("mount", place="C"))["error"]
            await c.post("mount", place="X")
            assert (await c.state())["drive"]["place"] == "X"
            assert (await c.post("cleanup"))["count"] == 0
            account.store.mib_per_second = 0.005                        # an upload of about a second
            put = asyncio.ensure_future(c.http.put(f"{c.app.mount.url}/slow.bin", data=b"x" * 5000))
            await asyncio.sleep(0.2)
            assert "not reached" in (await c.post("logout"))["error"]
            assert (await c.state())["waiting"] == 1
            assert (await c.post("quit_app"))["waiting"] == 1
            assert (await put).status == 201
            meta = tmp_path / "cache/vfsMeta/tgvault/a/b.txt"           # as rclone leaves it when unmounted
            meta.parent.mkdir(parents=True)
            meta.write_text('{"Dirty": true, "Size": 5}')
            await c.post("unmount")
            c.app.mount._unsent = None                                  # (the stub has no real stop)
            assert (await c.state())["waiting"] == 1
            assert "not reached" in (await c.post("logout"))["error"]   # would have deleted the only copy
            meta.write_text('{"Dirty": false, "Size": 5}')
            c.app.mount._unsent = None
            await c.post("logout")
            s = await c.until("login")
            assert s["account"] == ""
            with pytest.raises(OSError):
                system.load_key(tmp_path)
            assert not (tmp_path / "index.db").exists() and not (tmp_path / "cache").exists()
            async with c.http.get(f"{c.app.mount.url}/x") as r:
                assert r.status == 503                                  # locked
            assert "not possible" in (await c.post("mount", place="X"))["error"]
    run(go())


def test_deleted_header_is_restored(tmp_path):
    async def go():
        account = Account()
        async with running(tmp_path, account) as c:
            await to_drive(c, account)
        account.store.msgs = {k: m for k, m in account.store.msgs.items() if ":header:" not in m.text}
        async with running(tmp_path, account) as c:
            await c.until("ready")
        assert sum(":header:" in m.text for m in account.store.msgs.values()) == 1
        account.store.msgs.clear()                              # the whole channel was deleted
        account.channel_id = 43
        async with running(tmp_path, account) as c:
            s = await c.until("passphrase")
            assert s["newVault"] and "gone" in s["notice"]
    run(go())


def test_saved_key_of_another_vault_is_not_used(tmp_path):
    async def go():
        old, new = Account(), Account()
        (tmp_path / "other").mkdir()
        async with running(tmp_path, old) as c:
            await to_drive(c, old)
        async with running(tmp_path / "other", new) as c:
            await to_drive(c, new)
        async with running(tmp_path, new) as c:                 # this PC remembers the key of `old`
            assert not (await c.until("passphrase"))["newVault"]
    run(go())


@pytest.mark.parametrize("fails", [False, True])
def test_full_mode_button(tmp_path, monkeypatch, fails):
    starts = []
    real = Mount.start

    async def start(self, place):
        starts.append(place)
        await real(self, place)

    async def install(home, show):
        show("Downloading rclone: 40%")
        await asyncio.sleep(0.2)
        if fails:
            raise MountError("WinFsp was not installed.")
    monkeypatch.setattr(Mount, "start", start)
    monkeypatch.setattr(system, "install_full_mode", install)

    async def go():
        account = Account()
        async with running(tmp_path, account) as c:
            await to_drive(c, account)
            starts.clear()
            await c.post("full_mode")
            await asyncio.sleep(0.05)
            assert (await c.state())["drive"]["installing"] == "Downloading rclone: 40%"
            await c.post("full_mode")                           # a second click changes nothing
            await asyncio.sleep(0.4)
            s = await c.state()
            assert s["drive"]["installing"] == "" and s["drive"]["mounted"]
            assert len(starts) == (0 if fails else 1)
            assert s["drive"]["error"] == ("WinFsp was not installed." if fails else "")
    run(go())


def test_new_windows_user_is_asked_before_basic_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(Mount, "best_mode", "basic")

    async def install(home, show):
        monkeypatch.setattr(Mount, "best_mode", "full")

    async def go():
        account = Account()
        async with running(tmp_path, account) as c:
            d = (await to_drive(c, account))["drive"]
            assert d["needsSetup"] and not d["mounted"]         # no surprise drive with C:'s size
            await c.post("mount", place=d["place"])             # "Use basic mode"
            d = (await c.state())["drive"]
            assert d["mounted"] and not d["needsSetup"]
        async with running(tmp_path, account) as c:             # the choice is remembered
            assert (await c.until("ready"))["drive"]["mounted"]
        (tmp_path / "app.json").unlink()
        monkeypatch.setattr(system, "install_full_mode", install)
        async with running(tmp_path, account) as c:             # "Set up drive"
            assert (await c.until("ready"))["drive"]["needsSetup"]
            await c.post("full_mode")
            await asyncio.sleep(0.1)
            d = (await c.state())["drive"]
            assert d["mounted"] and not d["needsSetup"]
    run(go())


def test_damaged_download_is_refused(tmp_path, monkeypatch):
    from aiohttp import web

    from tgvault import fullmode

    async def go():
        app = web.Application()

        async def file(_request):
            return web.Response(body=b"not rclone")
        app.router.add_get("/x.zip", file)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/"
        for name, message in (("x.zip", "damaged"), ("missing", "Could not download")):
            monkeypatch.setattr(fullmode, "RCLONE", (url + name, "0" * 64))
            with pytest.raises(MountError, match=message):
                await fullmode.install_rclone(tmp_path, lambda text: None)
        assert not (tmp_path / "bin").exists()
        await runner.cleanup()
    run(go())


def test_local_server_refuses_strangers(tmp_path):
    async def go():
        async with running(tmp_path, Account()) as c:
            root = f"http://127.0.0.1:{c.app.port}"
            for path in ("/", "/ui/", "/ui/guess/api/state", "/d/guess/tgvault/"):
                async with c.http.get(root + path) as r:
                    assert r.status == 404
            async with c.http.get(c.app.url, headers={"Host": "evil.example"}) as r:
                assert r.status == 403                          # DNS rebinding
            async with c.http.get(c.app.url) as r:
                assert r.status == 200 and "default-src 'none'" in r.headers["Content-Security-Policy"]
            for action in ("nope", "quit", "show"):
                await c.post(action, status=404)
            await c.post("mount", status=400, wrong=1)
            async with c.http.post(c.app.url + "api/keys", data=b"not json") as r:
                assert r.status == 400
    run(go())


def test_settings_of_the_first_version_still_work(tmp_path):
    """app.json used to say "letter"."""
    (tmp_path / "app.json").write_text('{"letter": "Q", "automount": true}')

    async def go():
        account = Account()
        async with running(tmp_path, account) as c:
            assert (await to_drive(c, account))["drive"]["place"] == "Q"
    run(go())


@pytest.mark.parametrize("titles, want", [([], "new Golder"), (["tgvault"], "tgvault"), (["Golder"], "Golder"),
                                          (["tgvault", "Golder"], "Golder")])
def test_new_computer_finds_the_vault_under_both_names(tmp_path, monkeypatch, titles, want):
    """Before the app was called Golder, its channel was called tgvault. Missing it would start an empty vault."""
    from tgvault import session

    async def open_channel(client, name, cid, create):
        if name in titles:
            return name, 1
        if not create:
            raise SystemExit("not found")
        return f"new {name}", 2
    monkeypatch.setattr(session, "open_channel", open_channel)

    async def go():
        s = session.TelegramSession(1, GOOD_HASH, tmp_path)
        store, _ = await s.open_store("Golder", None)
        assert store.chan == want
        s.client.session.close()
    run(go())


@pytest.mark.skipif(not WINDOWS, reason="Windows only")
def test_autostart_moves_to_the_new_name(monkeypatch):
    import winreg

    from tgvault import windows
    key = r"Software\GolderTest"
    winreg.CreateKey(winreg.HKEY_CURRENT_USER, key).Close()
    monkeypatch.setattr(windows, "RUN_KEY", key)            # never the real one

    def values():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return [winreg.EnumValue(k, i)[0] for i in range(winreg.QueryInfoKey(k)[1])]
    try:
        windows.move_autostart()
        assert values() == [] and not windows.autostart_on()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "tgvault", 0, winreg.REG_SZ, "old")
        windows.move_autostart()
        assert values() == ["Golder"] and windows.autostart_on()
        windows.set_autostart(False)
        assert values() == []
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)


@pytest.mark.skipif(not WINDOWS, reason="Windows only")
def test_dpapi():
    from tgvault.winsec import protect, unprotect
    blob = protect(b"secret key")
    assert b"secret" not in blob and unprotect(blob) == b"secret key"
    with pytest.raises(OSError):
        unprotect(blob[:-1] + bytes([blob[-1] ^ 1]))


@pytest.mark.skipif(not WINDOWS, reason="Windows only, see test_mac.py")
def test_child_dies_with_parent(tmp_path):
    """A crashed app must not leave rclone (and a dead drive) behind."""
    code = ("import subprocess, sys, os; from tgvault.winsec import die_with_me;"
            "p = subprocess.Popen(['ping', '-n', '30', '127.0.0.1'], stdout=subprocess.DEVNULL);"
            "die_with_me(p.pid); print(p.pid, flush=True); os._exit(1)")
    pid = int(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout)
    for _ in range(30):
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
        if str(pid) not in out:
            return
        time.sleep(0.1)
    raise AssertionError("child survived")
