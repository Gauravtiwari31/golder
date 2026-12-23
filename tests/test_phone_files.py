"""The phone's file list: sorting, types, moving, favourites, storage."""
import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fake_app import Account
from test_app import to_drive
from test_phone import names, on_android, open_demo, phone  # noqa: F401 (on_android is a fixture)

from tgvault import phone_files
from tgvault.drive import Transfer
from tgvault.phone_files import KIND_OF, kind_of

run = asyncio.run
UI = Path(__file__).parents[1] / "tgvault" / "ui" / "phone"


async def put(c, path, data=b"x", mtime=1e9):
    rest = [data]

    async def read(_n):
        return rest.pop() if rest else b""
    return (await c.app.vault.write(path, read, None, mtime)).fid


async def ready(c, account, *folders):
    await to_drive(c, account)
    for f in folders:
        up, _, name = f.rpartition("/")
        assert (await c.post("mkdir", path=up or "/", name=name)) == {"path": f}


async def moved(c, items, to, **more):
    r = await c.post("move", items=[{"path": p, "id": i} for p, i in items], to=to, **more)
    for _ in range(300):
        w = (await c.state())["work"]
        if not w or w["finished"]:
            return r
        await asyncio.sleep(0.02)
    raise AssertionError(w)


def test_folders_know_what_is_in_them(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/Trip", "/Trip/Goa", "/Empty")
            await put(c, "/Trip/a.jpg", b"1" * 10, 1e9)
            await put(c, "/Trip/Goa/b.MP4", b"2" * 5, 2e9)
            await put(c, "/c", b"3")
            items = (await c.post("list", path="/"))["items"]
            assert [(e["name"], e["dir"], e.get("count"), e["size"], e["kind"]) for e in items] == [
                ("Empty", True, 0, 0, "folder"), ("Trip", True, 2, 15, "folder"), ("c", False, None, 1, "other")]
            assert items[1]["time"] == 2e9
            assert (await c.post("list", path="/Trip/Goa/gone/deep"))["path"] == "/Trip/Goa"
            assert [e["path"] for e in (await c.post("folders", path="/Trip"))["items"]] == ["/Trip/Goa"]
    run(go())


def test_types_and_search_work_together(tmp_path):
    assert [kind_of(n) for n in ("a.JPG", "b.tar.gz", "mp3", ".pdf", "no ending", "x.docx", "z.")] == \
        ["photo", "archive", "other", "other", "other", "document", "other"]
    assert len(KIND_OF) > 80

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/Goa trip")
            for p in ("/Goa trip/beach one.jpg", "/Goa trip/beach two.mp4", "/beach notes.pdf", "/cafe\u0301.txt", "/\u092f\u093e\u0924\u094d\u0930\u093e.jpg"):
                await put(c, p)

            async def found(text, **more):
                r = await c.post("search", text=text, **more)
                assert r["total"] == len(r["items"])
                return [e["name"] for e in r["items"]]
            assert await found("BEACH") == ["beach notes.pdf", "beach one.jpg", "beach two.mp4"]
            assert await found("one beach") == ["beach one.jpg"]                # every word, in any order
            assert await found("beach", kind="video") == ["beach two.mp4"]
            assert await found("goa") == ["Goa trip"] and await found("goa", kind="photo") == []
            assert await found("caf\u00e9") == ["cafe\u0301.txt"]               # the way a Mac writes it
            assert await found("\u092f\u093e\u0924") == ["\u092f\u093e\u0924\u094d\u0930\u093e.jpg"]
            assert await found(".tgvault") == []
            r = await c.post("everywhere", kinds=["photo", "video"])
            assert sorted(e["name"][:7] for e in r["items"]) == ["beach o", "beach t", "\u092f\u093e\u0924\u094d\u0930\u093e."]
            assert len((await c.post("everywhere", kinds=[]))["items"]) == 5
    run(go())


def test_moving_never_replaces_a_file(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/A", "/B")
            one, two = await put(c, "/A/x.txt", b"one"), await put(c, "/B/x.txt", b"two")
            other = await put(c, "/A/y.txt", b"y")

            r = await moved(c, [("/A/x.txt", one), ("/A/y.txt", other)], "/B")
            assert r == {"clashes": ["x.txt"], "count": 2, "folders": 0}                      # asks before it does anything
            assert await names(c, "/A") == ["x.txt", "y.txt"]
            await moved(c, [("/A/x.txt", one), ("/A/y.txt", other)], "/B", clash="skip")
            assert await names(c, "/A") == ["x.txt"] and await names(c, "/B") == ["x.txt", "y.txt"]
            await moved(c, [("/A/x.txt", one)], "/B", clash="both")
            assert await names(c, "/B") == ["x (1).txt", "x.txt", "y.txt"]
            ids = {e["name"]: e["id"] for e in (await c.post("list", path="/B"))["items"]}
            assert ids["x.txt"] == two and ids["x (1).txt"] == one              # both are still there, the id stays
            assert await names(c) == ["A", "B"]                                 # the empty folder too

            await moved(c, [("/B/x.txt", two), ("/B/x (1).txt", one)], "/A")
            await c.post("rename", path="/A/x (1).txt", name="x.txt")
            assert "already exists" in (await c.state())["error"]
            await moved(c, [("/A/x.txt", two)], "/")
            await c.post("rename", path="/A/x (1).txt", name="x.txt")
            r = await moved(c, [("/A/x.txt", one), ("/x.txt", two)], "/B")      # two of the same name at once
            assert r["clashes"] == ["x.txt"]
            await moved(c, [("/A/x.txt", one), ("/x.txt", two)], "/B", clash="both")
            assert await names(c, "/B") == ["x (1).txt", "x.txt", "y.txt"]
            assert {bytes(b"".join([d async for d in c.app.vault.open(c.app.vault.stat(f"/B/{n}"))]))
                    for n in ("x.txt", "x (1).txt")} == {b"one", b"two"}
    run(go())


def test_a_name_that_is_being_uploaded_is_taken(tmp_path):
    """The upload replaces what has its name when it is done, so nothing else may take that name meanwhile."""
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/A")
            old = await put(c, "/A/big.bin", b"old")
            account.store.mib_per_second = 0.5
            task = asyncio.create_task(put(c, "/big.bin", b"n" * 200_000))
            await asyncio.sleep(0.1)
            assert (await c.post("move", items=[{"path": "/A/big.bin", "id": old}], to="/"))["clashes"] == ["big.bin"]
            assert "already exists" in (await c.post("mkdir", path="/", name="big.bin"))["error"]
            await moved(c, [("/A/big.bin", old)], "/", clash="both")
            await task
            assert await names(c) == ["A", "big (1).bin", "big.bin"]

            inside = asyncio.create_task(put(c, "/A/new.bin", b"n" * 200_000))
            await asyncio.sleep(0.1)
            assert "being uploaded" in (await c.post("rename", path="/A", name="B"))["error"]
            await inside
            assert await names(c, "/A") == ["new.bin"]
    run(go())


def test_folders_move_with_everything_in_them(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/A", "/A/deep", "/B", "/B/A")
            for i in range(30):
                await put(c, f"/A/deep/{i}.txt")
            for to in ("/A", "/A/deep"):
                assert "into itself" in (await c.post("move", items=[{"path": "/A"}], to=to))["error"]
            assert (await c.post("move", items=[{"path": "/A"}], to="/"))["already"]
            assert "no longer there" in (await c.post("move", items=[{"path": "/A"}], to="/Gone"))["error"]
            assert "no longer there" in (await c.post("move", items=[{"path": "/Gone"}], to="/B"))["error"]
            assert "no longer there" in (await c.post("move", items=[{"path": "/"}], to="/B"))["error"]
            assert (await moved(c, [("/A", "")], "/B"))["clashes"] == ["A"]

            put_text, sent = account.store.put_text, []

            async def slow(text):
                sent.append(text)
                await asyncio.sleep(0.5)
                return await put_text(text)
            account.store.put_text = slow
            inside = c.app.vault.stat("/A/deep/3.txt").fid
            r = await c.post("move", items=[{"path": "/A"}, {"path": "/A/deep/3.txt", "id": inside}], to="/B", clash="both")
            w = (await c.state())["work"]
            assert r["work"] == w["id"] and w["total"] == 32 and 0 < w["done"] < 32 and not w["finished"]
            assert await names(c, "/B")                                         # the list can be read meanwhile
            assert "Moving" in (await c.post("remove", path="/B/A"))["error"]
            assert c.app.files_busy().startswith("Moving ")
            await moved(c, [], "/")
            for _ in range(200):
                if (await c.state())["work"]["finished"]:
                    break
                await asyncio.sleep(0.05)
            assert len(sent) == 32 and not c.app.files_busy()
            account.store.put_text = put_text
            assert await names(c) == ["B"] and await names(c, "/B") == ["A", "A (1)"]
            assert len(await names(c, "/B/A (1)/deep")) == 30
            assert c.app.vault.stat("/B/A (1)/deep/3.txt").fid == inside        # it stayed in its folder
    run(go())


def everything(c):
    """Every file with its content, also after reading the whole account again."""
    return sorted((r["path"], r["sha256"]) for r in c.app.index.list("/") if not r["path"].endswith("/.tgvault-folder"))


async def fill(c, account, count=40):
    await ready(c, account, "/A", "/A/deep", "/B")
    for i in range(count):
        await put(c, f"/A/deep/{i}.txt" if i % 2 else f"/A/{i}.txt", b"%d" % i)
    return sorted(sha for _, sha in everything(c))


async def work_done(c):
    for _ in range(300):
        s = await c.state()
        if s["work"]["finished"] and not s["syncing"]:
            return s["work"]
        await asyncio.sleep(0.02)
    raise AssertionError(s)


@pytest.mark.parametrize("broken", ["stopped", "offline"])
def test_a_folder_move_that_breaks_off_loses_nothing(tmp_path, monkeypatch, broken):
    monkeypatch.setattr(phone_files, "QUICK", 30)       # a slow computer must not turn the answer into background work
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            content = await fill(c, account)
            put_text, sent = account.store.put_text, []

            async def slow(text):
                sent.append(text)
                if broken == "offline" and len(sent) > 20:
                    raise ConnectionError
                message = await put_text(text)          # Telegram has it before we hear about it
                await asyncio.sleep(0.1)
                return message
            account.store.put_text = slow
            task = asyncio.create_task(c.post("move", items=[{"path": "/A"}], to="/B"))
            if broken == "stopped":
                await asyncio.sleep(0.25)
                c.app.work.stop = True
                c.app.step.cancel()
                assert not (await task).get("error")
            else:
                error = (await task)["error"]
                assert "No connection" in error and "of 42 files were done, the rest is still in A" in error
            account.store.put_text = put_text
            if broken == "stopped":
                w = await work_done(c)
                assert w["stopped"] and 0 < w["done"] < 42 and not w["failed"]
            await asyncio.sleep(0.3)
            assert sorted(sha for _, sha in everything(c)) == content
            assert c.app.count_below("/A") and c.app.count_below("/B/A") and not c.app.moving
            here = everything(c)
            await c.app.vault.rebuild()
            assert everything(c) == here                # the list already was what Telegram has

            r = await c.post("move", items=[{"path": "/A"}], to="/B")
            assert r["clashes"] == ["A"] and r["folders"] == 1
            assert not (await c.post("move", items=[{"path": "/A"}], to="/B", clash="merge")).get("error")
            assert (await work_done(c))["failed"] == 0
            assert await names(c) == ["B"] and await names(c, "/B") == ["A"]
            assert sorted(sha for _, sha in everything(c)) == content
            assert [p for p, _ in everything(c)] == sorted(f"/B/A/deep/{i}.txt" if i % 2 else f"/B/A/{i}.txt" for i in range(40))
    run(go())


def test_merging_keeps_files_of_the_same_name(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/A", "/A/x", "/A/empty", "/B", "/B/A", "/B/A/x")
            for p in ("/A/1.txt", "/A/x/2.txt", "/B/A/1.txt", "/B/A/x/2.txt", "/A/x/3.txt"):
                await put(c, p, p.encode())
            before = sorted(sha for _, sha in everything(c))
            await c.post("move", items=[{"path": "/A"}], to="/B", clash="merge")
            await work_done(c)
            assert [p for p, _ in everything(c)] == ["/B/A/1 (1).txt", "/B/A/1.txt", "/B/A/x/2 (1).txt", "/B/A/x/2.txt", "/B/A/x/3.txt"]
            assert sorted(sha for _, sha in everything(c)) == before
            assert await names(c) == ["B"] and await names(c, "/B/A") == ["empty", "x", "1 (1).txt", "1.txt"]
    run(go())


def test_the_app_can_be_used_during_a_long_merge(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await fill(c, account)
            await c.post("mkdir", path="/B", name="A")
            put_text, pause = account.store.put_text, 0.3          # 12 seconds for the whole merge

            async def slow(text):
                message = await put_text(text)
                await asyncio.sleep(pause)
                return message
            account.store.put_text = slow
            assert (await c.post("move", items=[{"path": "/A"}], to="/B", clash="merge"))["work"]
            upload = Transfer("/A/new.txt", 3)          # somebody uploads to the folder that is being emptied
            upload.state = "uploading"
            c.app.vault.transfers.append(upload)
            since = time.monotonic()
            assert not (await c.post("mkdir", path="/", name="Meanwhile")).get("error")
            assert "already exists" in (await c.post("mkdir", path="/", name="Meanwhile"))["error"]
            assert time.monotonic() - since < 5 and not (await c.state())["work"]["finished"]
            assert "Moving" in c.app.files_busy()
            pause = 0
            w = await work_done(c)
            assert w["done"] == w["total"] and not w["failed"]
            assert await names(c) == ["A", "B", "Meanwhile"]            # the upload still finds its folder
            c.app.vault.transfers.remove(upload)
    run(go())


def test_stopping_a_delete_keeps_the_rest(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await fill(c, account)
            put_text = account.store.put_text

            async def slow(text):
                message = await put_text(text)
                await asyncio.sleep(0.4)
                return message
            account.store.put_text = slow
            assert (await c.post("remove", path="/A"))["work"]
            assert not (await c.post("stop_work")).get("error")
            account.store.put_text = put_text
            w = await work_done(c)
            assert w["stopped"] and 0 < w["done"] < 42 and 0 < c.app.count_below("/A") < 42
            await asyncio.sleep(0.2)
            left = everything(c)
            await c.app.vault.rebuild()
            assert everything(c) == left and left
    run(go())


def test_deleting_several_touches_only_what_was_chosen(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/A")
            a, b = await put(c, "/a.txt", b"a"), await put(c, "/b.txt", b"b")
            await put(c, "/A/c.txt", b"c")
            await c.app.vault.rename("/a.txt", "/a2.txt")                       # renamed on another device,
            new = await put(c, "/a.txt", b"new")                                # where a new file took the name
            assert not (await c.post("remove_many", items=[{"path": "/a.txt", "id": a}, {"path": "/A"}])).get("error")
            assert await names(c) == ["a.txt", "b.txt"]
            assert c.app.vault.stat("/a.txt").fid == new and c.app.vault.stat("/b.txt").fid == b
            assert "no longer there" in (await c.post("remove_many", items=[{"path": "/a.txt", "id": a}]))["error"]

            async def offline(*_):
                raise ConnectionError
            account.store.put_text, real = offline, account.store.put_text
            assert "No connection" in (await c.post("remove", path="/b.txt"))["error"]
            assert not (await c.post("remove_many", items=[{"path": "/a.txt", "id": new}, {"path": "/b.txt", "id": b}])).get("error")
            w = (await c.state())["work"]
            assert w["finished"] and w["failed"] == 1 and "No connection" in w["error"]
            account.store.put_text = real
            assert await names(c) == ["a.txt", "b.txt"]
    run(go())


def test_favourites_and_recent_files(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/A")
            a, b = await put(c, "/a.txt"), await put(c, "/b.txt")

            async def marked(which):
                return [e["path"] for e in (await c.post("marked", which=which))["items"]]
            await c.post("favourite", ids=[a, "unknown"], on=True)
            await c.post("favourite", ids=[b], on=True)
            await c.post("opened", id=b)
            await c.post("opened", id=a)
            await c.post("opened", id=b)
            assert await marked("fav") == ["/b.txt", "/a.txt"] and await marked("recent") == ["/b.txt", "/a.txt"]
            await c.post("rename", path="/a.txt", name="new name.txt")
            await moved(c, [("/new name.txt", a)], "/A")
            assert await marked("fav") == ["/b.txt", "/A/new name.txt"]
            assert [e["fav"] for e in (await c.post("list", path="/A"))["items"]] == [True]
            await c.post("favourite", ids=[b], on=False)
            await c.post("remove", path="/A/new name.txt")
            assert await marked("fav") == [] and await marked("recent") == ["/b.txt"]
            await c.post("favourite", ids=[b], on=True)
        async with phone(tmp_path, account) as (c, _):                          # they survive a restart
            await c.until("ready")
            assert [e["path"] for e in (await c.post("marked", which="fav"))["items"]] == ["/b.txt"]
            assert (tmp_path / "files" / "marks.json").exists()
            assert "b.txt" not in (tmp_path / "files" / "marks.json").read_text()
            assert not await c.post("logout")
            assert not (tmp_path / "files" / "marks.json").exists()
            assert c.app.marks == {"fav": {}, "recent": {}}
        for bad in ("", "[]", '{"fav": 3, "recent": {}}'):
            (tmp_path / "files" / "marks.json").write_text(bad)
            async with phone(tmp_path, account) as (c, _):
                assert c.app.marks == {"fav": {}, "recent": {}}
    run(go())


def test_marks_of_the_demo_stay_in_the_demo(tmp_path):
    async def go():
        async with phone(tmp_path, Account()) as (c, _):
            await open_demo(c)
            await c.post("favourite", ids=[c.app.vault.stat("/Welcome.txt").fid], on=True)
            assert (tmp_path / "files" / "demo" / "marks.json").exists()
            await c.post("logout")
            assert c.app.marks == {"fav": {}, "recent": {}}
            assert not (tmp_path / "files" / "marks.json").exists()
    run(go())


def test_space_finds_files_with_the_same_content(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account, "/A")
            same = os.urandom(1000)
            await put(c, "/new.jpg", same, 2e9)
            await put(c, "/A/old.jpg", same, 1e9)
            await put(c, "/A/third.pdf", same, 1.5e9)
            for name in ("/small 1.txt", "/small 2.txt"):
                await put(c, name, b"hi")
            for name in ("/empty 1.txt", "/empty 2.txt"):                       # nothing to gain here
                await put(c, name, b"")
            await put(c, "/big.zip", bytes(5000))
            r = await c.post("space")
            assert r["kinds"]["photo"] == [2, 2000] and r["kinds"]["document"] == [5, 1004] and r["kinds"]["archive"] == [1, 5000]
            assert r["kinds"]["video"] == [0, 0]
            assert [e["name"] for e in r["largest"]][:2] == ["big.zip", "new.jpg"]
            assert [[e["name"] for e in g] for g in r["same"]] == [["old.jpg", "third.pdf", "new.jpg"], ["small 1.txt", "small 2.txt"]]
            assert r["groups"] == 2 and r["extra"] == 2002
    run(go())


def test_the_list_is_read_again_only_after_a_change(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await ready(c, account)
            await put(c, "/a.txt")
            first = await c.app.tree()
            await c.post("list", path="/")
            assert await c.app.tree() is first
            await c.post("rename", path="/a.txt", name="b.txt")
            assert await names(c) == ["b.txt"] and await c.app.tree() is not first
    run(go())


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_sorting():
    """The page sorts, so this runs its script."""
    entries = [{"name": n, "dir": d, "size": s, "time": t} for n, d, s, t in (
        ("file 10.txt", False, 5, 3), ("file 2.txt", False, 9, 1), ("File 1.pdf", False, 9, 2), ("Zoo", True, 1, 9), ("apple", True, 7, 8),
        ("\u0915\u092e\u0932.txt", False, 1, 4), ("\u0905\u0928\u093e\u0930.txt", False, 2, 5), ("\u0906\u092e 10.txt", False, 2, 6), ("\u0906\u092e 9.txt", False, 2, 7))]
    script = """
const { readFileSync } = require("fs"), vm = require("vm");
const box = vm.createContext({ console });
vm.runInContext(readFileSync(process.argv[1], "utf8") + ";globalThis.sorted = sorted;", box);
const entries = JSON.parse(readFileSync(0, "utf8")), out = {};
for (const order of ["name", "-name", "time", "-time", "size", "-size", "kind", "-kind", "nonsense"])
  out[order] = box.sorted(entries, order).map(e => e.name);
console.log(JSON.stringify(out));
"""
    done = subprocess.run(["node", "-e", script, str(UI / "filelist.js")], input=json.dumps(entries), capture_output=True,
                          text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    hindi = ["\u0905\u0928\u093e\u0930.txt", "\u0906\u092e 9.txt", "\u0906\u092e 10.txt", "\u0915\u092e\u0932.txt"]
    assert out["name"] == ["apple", "Zoo", "File 1.pdf", "file 2.txt", "file 10.txt", *hindi] == out["nonsense"]
    assert out["-name"] == ["Zoo", "apple", *hindi[::-1], "file 10.txt", "file 2.txt", "File 1.pdf"]
    assert out["-size"][:4] == ["apple", "Zoo", "File 1.pdf", "file 2.txt"]                 # folders stay first, equal sizes by name
    assert out["size"][:3] == ["Zoo", "apple", hindi[3]]
    assert out["time"][2:5] == ["file 2.txt", "File 1.pdf", "file 10.txt"] and out["-time"][2] == hindi[1]
    assert out["kind"][2:4] == ["File 1.pdf", "file 2.txt"] and out["-kind"][-1] == "File 1.pdf"
