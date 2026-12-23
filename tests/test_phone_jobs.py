"""The phone's transfer queue: pause, network, retries, restarts, cancelling, several files at once."""
import asyncio
import json
import os
import time

from fake_app import Account
from test_app import to_drive
from test_phone import names, on_android, phone, settled  # noqa: F401  (on_android is a fixture)

from tgvault import phone_jobs
from tgvault.app import App
from tgvault.phone_files import Files
from tgvault.phone_jobs import Jobs, name_in, short_name
from tgvault.phone_view import View

run = asyncio.run
MIB = 2**20


def make(folder, *sizes):
    for i, n in enumerate(sizes):
        (folder / f"{i}.bin").write_bytes(os.urandom(n))
    return [f"{i}.bin" for i in range(len(sizes))]


async def until(check, seconds=5):
    for _ in range(int(seconds / 0.02)):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("it never happened")


def job(app, name):
    return next(j for j in app.jobs if j.name == name)


def small_pieces(app, account):
    app.vault.chunk_size = 20_000
    account.store.mib_per_second = 0.05         # 0.4 seconds for a piece, two at a time


def test_the_parts_of_the_app_do_not_overwrite_each_other():
    own = [{n for n in vars(part) if not n.startswith("__")} for part in (Files, Jobs, View)]
    for a in own:
        for b in own:
            assert a is b or not a & b, a & b
    assert not own[1] & set(vars(App)) - {"waiting"}


def test_pause_keeps_what_was_sent_and_lets_others_pass(tmp_path):
    uris = make(tmp_path, 200_000, 30_000, 30_000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            small_pieces(c.app, account)
            c.app.picked(uris, "/", True)
            big = lambda: job(c.app, "0.bin")       # noqa: E731
            await until(lambda: len(big().sent) >= 2)
            sent = len(big().sent)
            await c.post("pause", id=big().id)
            await until(lambda: job(c.app, "2.bin").state == "done")            # the small ones went past
            assert big().state == "paused" and big().id in c.app.running
            assert sent <= len(big().sent) <= sent + 4
            await c.post("continue", id=big().id)
            await settled(c)
            assert await names(c) == uris and len(big().sent) == 10             # not one piece twice
            assert len(account.store.blobs) == 10 + 2 + 2
            assert c.app.vault.up_slots._value == c.app.vault.workers           # every place was given back

            c.app.picked(["0.bin"], "/", True)
            await c.post("pause")                                               # everything
            await asyncio.sleep(0.3)
            s = await c.state()
            assert s["hold"] == "paused" and s["jobs"][0]["state"] == "running"
            await c.post("continue")
            await settled(c)
            assert (await c.state())["hold"] == ""
            await c.post("pause")                                               # nothing to pause: the next one starts
            await asyncio.sleep(0.1)
            c.app.picked(["1.bin"], "/", True)
            await settled(c)
            assert len(await names(c)) == 5
    run(go())


def test_wifi_only_waits_and_goes_on_by_itself(tmp_path):
    uris = make(tmp_path, 200_000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            await to_drive(c, account)
            small_pieces(c.app, account)
            begun, put = [], account.store.put_blob

            async def counted(*args):
                begun.append(args[1])
                return await put(*args)
            account.store.put_blob = counted
            c.app.picked(uris, "/", True)
            await until(lambda: len(c.app.jobs[0].sent) >= 2)
            await c.post("wifi_only", on=True)
            assert (await c.state())["hold"] == ""
            c.app.network("metered")
            on_the_way = len(begun)
            await until(lambda: len(c.app.jobs[0].sent) == on_the_way, 20)      # what Telegram has begun may finish
            await asyncio.sleep(1)
            assert len(begun) == on_the_way < 10 and (await c.state())["hold"] == "wifi"        # nothing new begins
            note = json.loads(c.app.said)
            assert note["title"] == "Waiting for Wi-Fi" and not note["awake"] and not note["paused"]
            c.app.network("none")
            assert (await c.state())["hold"] == "offline"
            c.app.network("free")
            await settled(c)
            assert len(c.app.jobs[0].sent) == 10 and await names(c) == uris

            c.app.network("metered")                                            # what the user opens does not wait
            await c.post("fetch", path="/0.bin")
            await c.post("fetch", path="/0.bin", kind="open")
            await until(lambda: any(x[0] == "view" for x in native.calls))
            assert [j.state for j in c.app.jobs if j.kind == "down"] == ["waiting"]
            await c.post("wifi_only", on=False)
            await settled(c)
            assert (tmp_path / "Download/0.bin").stat().st_size == 200_000
    run(go())


def test_lost_connection_is_tried_again_with_growing_pauses(tmp_path):
    uris = make(tmp_path, 1000, 1000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            account.store.fail_after = 0
            c.app.picked(uris[:1], "/", True)
            await until(lambda: c.app.jobs[0].tries == 1)
            j = c.app.jobs[0]
            first = j.again - time.time()
            s = (await c.state())["jobs"][0]
            assert s["state"] == "waiting" and s["again"] > time.time() and s["error"] == "No connection to Telegram"
            assert "try again" in json.loads(c.app.said)["title"]
            c.app.network("none")
            c.app.network("free")                                               # back again: no more waiting
            await until(lambda: j.tries == 2)
            assert j.again - time.time() > 2 * first
            account.store.fail_after = None
            c.app.opened_again()
            await settled(c)
            assert await names(c) == ["0.bin"]

            account.store.fail_after, j = 0, None
            c.app.picked(uris[1:], "/", True)
            for n in range(1, len(phone_jobs.PAUSES) + 1):
                await until(lambda: c.app.jobs[-1].tries == n)      # noqa: B023
                c.app.opened_again()
            await until(lambda: c.app.jobs[-1].state == "failed")               # not for ever
            account.store.fail_after = None
            await c.post("retry")
            await settled(c)
            assert await names(c) == uris
    run(go())


def test_other_errors_are_not_tried_again(tmp_path):
    (tmp_path / "gone.bin").write_bytes(b"x")

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            await to_drive(c, account)
            c.app.pumps[0].cancel()
            c.app.picked(["gone.bin"], "/", True)
            (tmp_path / "gone.bin").unlink()
            c.app.pumps[0] = asyncio.create_task(c.app.pump())
            j = (await settled(c))[0]
            assert j["state"] == "failed" and "Choose it again" in j["error"]
            await until(lambda: any(x[0] == "ended" for x in native.calls))
            assert ("ended", "1 file failed", "") in native.calls
            await c.post("clear_jobs", state="failed")
            assert ("release", "gone.bin") in native.calls and not c.app.jobs
    run(go())


def test_never_replaces_a_file_that_got_the_name_meanwhile(tmp_path):
    """The vault removes the old copy of a path when it finishes an upload. Here that copy is another file."""
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "photo.jpg").write_bytes(b"new" * 10_000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            account.store.mib_per_second = 0.02         # 1.5 seconds, so that it is still running below
            c.app.picked(["a/photo.jpg"], "/", True)
            await until(lambda: c.app.jobs[0].state == "running" and c.app.jobs[0].target)
            rest = [b"from the computer"]

            async def read(_n):
                return rest.pop() if rest else b""
            await c.app.vault.write("/photo.jpg", read)                         # as if a refresh had found it
            assert c.app.jobs[0].state == "running"
            account.store.mib_per_second = 100
            await settled(c)
            assert await names(c) == ["photo (1).jpg", "photo.jpg"]
            sizes = {e["name"]: e["size"] for e in (await c.post("list", path="/"))["items"]}
            assert sizes == {"photo.jpg": 17, "photo (1).jpg": 30_000}
            await asyncio.sleep(0.1)
            assert len(account.store.blobs) == 2                                # the pieces of the first try are gone
    run(go())


def test_a_thousand_files_are_all_uploaded(tmp_path, monkeypatch):
    (tmp_path / "x.bin").write_bytes(b"1")

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            await c.post("pause")
            c.app.settings["paused"] = True
            c.app.picked([f"{i}.bin" for i in range(1000)], "/", True, [{"name": f"{i}.bin"} for i in range(1000)])
            s = await c.state()
            assert len(s["jobs"]) <= 200 and s["jobCounts"]["waiting"] == 1000
            assert s["jobs"][-1]["name"] == "0.bin"                             # the next ones are shown
            saved = json.loads((tmp_path / "files/uploads.json").read_text())
            assert len(saved) == 1000
            c.app.picked(["x.bin"], "/", True)
            await c.post("cancel_all")
            assert (await c.state())["jobs"] == []
    run(go())


def test_restart_right_after_the_upload_does_not_send_it_twice(tmp_path):
    uris = make(tmp_path, 5000, 5000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            c.app.picked(uris, "/", True)
            before = (tmp_path / "files/uploads.json").read_text()
            c.app.save_jobs = lambda: None                                      # stopped before it was written down
            await settled(c)
            started = (tmp_path / "files/started.json").read_text()
        (tmp_path / "files/uploads.json").write_text(before)
        (tmp_path / "files/started.json").write_text(started)
        (tmp_path / "files/index.db").unlink()                                  # the list has to be read first
        async with phone(tmp_path, account) as (c, _):
            await c.until("ready")
            assert [j["state"] for j in await settled(c)] == ["done", "done"]
            assert await names(c) == uris and len(account.store.blobs) == 2
    run(go())


def test_what_cannot_go_on_after_a_restart_says_so(tmp_path):
    uris = make(tmp_path, 100_000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            c.app.picked(uris, "/", True)
            await settled(c)
            account.store.mib_per_second = 0.01
            c.app.picked(uris, "/", False)                                      # shared by another app
            fast = account.store.get_blob

            async def slow(msg_id, progress=None):
                await asyncio.sleep(5)
                return await fast(msg_id, progress)
            account.store.get_blob = slow
            await c.post("fetch", path="/0.bin")
            await until(lambda: c.app.jobs[-1].out)
            out = c.app.jobs[-1].out
            open(out, "wb").close()
        account.store.get_blob, account.store.mib_per_second = fast, 0
        assert json.loads((tmp_path / "files/uploads.json").read_text())[-1]["out"] == out
        async with phone(tmp_path, account) as (c, native):
            assert native.finished == [False]                                   # the half file is deleted
            await c.until("ready")
            up, down = sorted(await settled(c), key=lambda j: j["kind"], reverse=True)
            assert up["state"] == "failed" and "Share it again" in up["error"]
            assert down["state"] == "done" and (tmp_path / "Download/0.bin").stat().st_size == 100_000
    run(go())


def test_cancel_at_every_moment(tmp_path):
    uris = make(tmp_path, 100_000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            small_pieces(c.app, account)
            for i in range(12):
                c.app.picked(uris, "/", True)
                await asyncio.sleep(i * 0.1)
                if i % 3 == 0:
                    await c.post("pause", id=c.app.jobs[-1].id)
                await c.post("cancel", id=c.app.jobs[-1].id)
                await c.post("cancel", id="nothing")
            await asyncio.sleep(0.3)
            assert not [j for j in c.app.jobs if j.state != "done"] and not c.app.running
            assert c.app.vault.up_slots._value == c.app.vault.workers
            account.store.mib_per_second = 0
            c.app.picked(uris, "/", True)
            await settled(c)
            await asyncio.sleep(0.1)
            stored = await names(c)
            assert stored and len(account.store.blobs) == 5 * len(stored)       # nothing half is left behind
            assert not c.app.vault.busy
    run(go())


def test_several_files_at_once(tmp_path):
    uris = make(tmp_path, 1000, 2000, 3000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            await to_drive(c, account)
            await c.post("mkdir", path="/", name="Trip")
            await c.post("mkdir", path="/", name="Empty")
            c.app.picked(uris[:2], "/Trip", True)
            c.app.picked(uris[2:], "/", True)
            await settled(c)
            await c.post("clear_jobs")
            assert not (await c.post("fetch_many", paths=["/Trip", "/Trip/0.bin", "/2.bin"], kind="down"))
            assert [j["state"] for j in await settled(c)] == ["done"] * 3       # not one twice
            assert sorted(p.name for p in (tmp_path / "Download").rglob("*.bin")) == uris
            assert "cannot be shared" in (await c.post("fetch_many", paths=["/Trip", "/2.bin"], kind="share"))["error"]
            assert "empty" in (await c.post("fetch", path="/Empty"))["error"]
            assert not (await c.post("fetch_many", paths=["/Trip/0.bin", "/2.bin"], kind="share"))
            await settled(c)
            _, paths, mime = next(x for x in native.calls if x[0] == "shareMany")
            assert [os.path.getsize(p) for p in paths] == [1000, 3000] and mime == "application/octet-stream"
            assert (await c.state())["temp"] >= 0
            c.app.temp_at = 0
            assert (await c.state())["temp"] >= 4000
            assert not (await c.post("clear_temp"))
            assert not any(os.path.exists(p) for p in paths)
            c.app.room_for = lambda size: (_ for _ in ()).throw(phone_jobs.Refused("There is not enough free space"))
            assert "free space" in (await c.post("fetch", path="/2.bin"))["error"]
    run(go())


def test_long_and_hindi_names(tmp_path):
    name = "\u092e\u0947\u0930\u0940 \u091b\u0941\u091f\u094d\u091f\u0940 " * 14 + ".jpg"
    assert len(name.encode()) > 255 >= len(short_name(name).encode()) and short_name(name).endswith(".jpg")
    assert short_name("photo.jpg") == "photo.jpg" and len(short_name("." + "x" * 400)) == 240
    (tmp_path / "0.bin").write_bytes(b"photo")

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            await to_drive(c, account)
            c.app.picked(["0.bin"], "/", True, [{"name": name, "size": 5}])
            await settled(c)
            found = (await c.post("list", path="/"))["items"][0]
            assert found["name"] == name
            await c.post("fetch", path=found["path"], kind="open")
            assert all(j["state"] == "done" for j in await settled(c))
            path = next(x[1] for x in native.calls if x[0] == "view")
            assert open(path, "rb").read() == b"photo"
    run(go())


def test_buttons_in_the_notification(tmp_path):
    uris = make(tmp_path, 100_000, 60_000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            await to_drive(c, account)
            small_pieces(c.app, account)
            c.app.picked(uris, "/", True)
            await until(lambda: c.app.said and json.loads(c.app.said)["percent"] > 0)
            note = json.loads(c.app.said)
            assert note["title"] == "Uploading 0.bin" and note["text"].endswith(", 1 more") and note["awake"]
            c.app.button("pause")
            await until(lambda: json.loads(c.app.said)["paused"])
            assert json.loads(c.app.said)["text"] == "2 files left"
            c.app.button("continue")
            await until(lambda: not json.loads(c.app.said)["paused"])
            c.app.timed_out()                                                   # six hours are over
            await until(lambda: json.loads(c.app.said)["title"] == "Open Golder to continue")
            c.app.opened_again()
            await until(lambda: json.loads(c.app.said)["title"].startswith("Uploading"))
            c.app.button("cancel")
            await until(lambda: c.app.said == "")
            assert [(j.state, j.error) for j in c.app.jobs] == [("failed", "Cancelled")] * 2
            account.store.mib_per_second = 0
            await c.post("retry")
            await settled(c)
            assert await names(c) == uris
            await until(lambda: any(x[0] == "ended" for x in native.calls))
            assert ("ended", "2 files uploaded", "") in native.calls
    run(go())


def test_uploads_follow_a_renamed_folder(tmp_path):
    uris = make(tmp_path, 10, 10)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            await c.post("mkdir", path="/", name="Trip")
            await c.post("pause")
            c.app.settings["paused"] = True
            c.app.picked(uris, "/Trip", True)
            c.app.folder_moved("/Trip", "/Goa")
            c.app.folder_moved("/Go", "/no")
            assert {j.path for j in c.app.jobs} == {"/Goa"}
    run(go())


def test_log_out_without_the_passphrase_is_possible_with_waiting_files(tmp_path):
    uris = make(tmp_path, 10)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
        (tmp_path / "files/key.bin").unlink()
        async with phone(tmp_path, account) as (c, _):
            c.app.picked(uris, "/", True)
            await c.until("passphrase")
            assert not await c.post("logout")
            assert (await c.until("login"))["stage"] == "login" and not c.app.jobs
    run(go())


def test_nothing_is_answered_while_the_app_is_locked(tmp_path):
    uris = make(tmp_path, 100_000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, native):
            await to_drive(c, account)
            small_pieces(c.app, account)
            assert (await c.state())["lock"] == -1
            c.app.picked(uris, "/", True)
            native.is_locked = True
            for path in ("api/state", "view/thumb/abc", "view/file/abc"):
                async with c.http.get(c.app.url + path) as r:
                    assert r.status == 403, path
            async with c.http.post(c.app.url + "api/list", json={"path": "/"}) as r:
                assert r.status == 403
            await until(lambda: job(c.app, "0.bin").state == "done")            # uploads go on
            native.is_locked = False
            assert await names(c) == uris

            native.has_lock = False
            assert "PIN" in (await c.post("lock", after=0))["error"] and native.lock_after == -1
            native.has_lock = True
            assert "error" in await c.post("lock", after=7)
            await c.post("lock", after=60)
            await c.post("hide", on=True)
            s = await c.state()
            assert s["lock"] == 60 and s["hide"]
    run(go())


def test_only_real_colours_reach_android_and_the_page(tmp_path):
    async def go():
        async with phone(tmp_path, Account()) as (c, native):
            good = {"bg": "#f5f7fb", "fill": "#155eef"}
            assert "error" not in await c.post("look", light=good, dark=good)
            assert ("look", {"look": "", "black": False, "opening": True, "light": good, "dark": good}) in native.calls
            for bad in ({"bg": "red"}, {"bg": "#12345"}, {"b g": "#123456"}, {"bg": None}, []):
                assert "error" in await c.post("look", light=good, dark=bad)
            await c.post("pref", name="look", value="forest")
            await c.post("pref", name="black", value=True)
            await c.post("pref", name="theme", value='"><script>')
            async with c.http.get(c.app.url + "?top=24.0&bottom=16.0") as r:
                assert '<html lang="en" data-look="forest" data-black>' in await r.text()
    run(go())


def test_a_file_without_a_name_gets_the_one_in_its_address():
    assert name_in("content://some.app/external/Download/My%20report%202.pdf") == "My report 2.pdf"
    assert name_in("content://some.app/document/primary%3ADCIM%2F%E0%A4%AE%E0%A5%87%E0%A4%B2%E0%A4%BE.jpg") == "मेला.jpg"
    for uri in ("content://media/external/images/media/1000034", "content://some.app/", "content://some.app/a/..", "x/.pdf"):
        assert name_in(uri) == "File", uri
