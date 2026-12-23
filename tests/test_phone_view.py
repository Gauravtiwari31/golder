"""Files opened inside the phone app: streaming, the pieces on the phone, thumbnails, PDF, documents."""
import asyncio
import io
import json
import os
import sqlite3
import zipfile
from datetime import date, datetime, time, timedelta
from struct import pack

import pytest
from browser import BROWSER, in_page
from fake_app import Account
from fake_phone import FakeMedia
from test_app import to_drive
from test_phone import on_android, phone  # noqa: F401 (on_android is a fixture)

from tgvault import phone_view, phone_view_cache
from tgvault import phone_view_docs as docs
from tgvault.phone_view_docs import Cannot, open_document, shown, shown_number

Image = pytest.importorskip("PIL.Image")
run = asyncio.run
MB = 2**20


@pytest.fixture(autouse=True)
def media(monkeypatch):
    m = FakeMedia()
    monkeypatch.setattr(phone_view, "make_media", lambda: m)
    monkeypatch.setattr(phone_view_cache, "LINGER", 0.05)
    return m


def picture(w=600, h=400, kind="JPEG"):
    out = io.BytesIO()
    Image.effect_noise((w, h), 40).convert("RGB").save(out, kind)
    return out.getvalue()


async def put(c, path, data):
    file = io.BytesIO(data)

    async def read(n):
        return file.read(n)
    return (await c.app.vault.write(path, read, None, 1e9)).fid


async def get(c, path, method="GET", **headers):
    async with c.http.request(method, c.app.url + "view/" + path, headers=headers) as r:
        return r.status, await r.read(), r.headers


async def thumb(c, fid, status=200):
    """Waits until a thumbnail is ready, or until it is clear that there will be none."""
    for _ in range(200):
        code, data, head = await get(c, "thumb/" + fid)
        if code == 200 or "X-Soon" not in head:
            assert code == status
            return data
        await asyncio.sleep(0.05)
    raise AssertionError("no thumbnail")


def count_fetches(account, monkeypatch):
    asked, real = [], account.store.get_blob

    async def get_blob(msg_id, progress=None):
        asked.append(msg_id)
        return await real(msg_id)
    monkeypatch.setattr(account.store, "get_blob", get_blob)
    return asked


# -------------------------------------------------------------------- the content
def test_parts_of_a_file(tmp_path):
    data = os.urandom(300_000)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            c.app.vault.chunk_size = 65536                      # several pieces
            fid = await put(c, "/Film.mp4", data)
            status, body, head = await get(c, f"file/{fid}/Film.mp4")
            assert (status, body, head["Content-Type"], head["Accept-Ranges"]) == (200, data, "video/mp4", "bytes")
            for asked, a, b in (("0-", 0, 300_000), ("65530-65540", 65530, 65541), ("70000-299999", 70000, 300_000), ("-500", 299_500, 300_000),
                                ("299999-999999999", 299_999, 300_000), ("-999999999", 0, 300_000)):
                status, body, head = await get(c, f"file/{fid}/x", Range="bytes=" + asked)
                assert (status, body == data[a:b], head["Content-Range"]) == (206, True, f"bytes {a}-{b - 1}/300000"), asked
            status, body, head = await get(c, f"file/{fid}/x", Range="bytes=300000-")
            assert (status, body, head["Content-Range"]) == (416, b"", "bytes */300000")
            for nonsense in ("bytes=9-3", "bytes=0-1,5-6", "pages=1"):
                assert (await get(c, f"file/{fid}/x", Range=nonsense))[:2] == (200, data)
            status, body, head = await get(c, f"file/{fid}/x", "HEAD")
            assert (status, body, head["Content-Length"]) == (200, b"", "300000")
            empty = await put(c, "/empty.txt", b"")
            assert (await get(c, f"file/{empty}/x"))[:2] == (200, b"")
            assert (await get(c, f"file/{empty}/x", Range="bytes=0-"))[0] == 416
    run(go())


def test_nothing_from_a_file_runs_as_a_page(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            for name in ("a.html", "a.htm", "a.svg", "a.xml", "a.js", "a.xhtml", "a.pdf", "a", "a.exe"):
                fid = await put(c, "/" + name, b"<script>alert(1)</script>")
                _, _, head = await get(c, f"file/{fid}/{name}")
                assert head["Content-Type"] in ("text/plain; charset=utf-8", "application/octet-stream"), name
                assert head["X-Content-Type-Options"] == "nosniff"
                assert head["Content-Security-Policy"] == "default-src 'none'; sandbox"
                _, _, head = await get(c, f"photo/{fid}")
                assert "sandbox" in head["Content-Security-Policy"] or "script-src 'self'" in head["Content-Security-Policy"]
    run(go())


def test_wrong_addresses(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            fid = await put(c, "/a.txt", b"hello")
            for path in ("file/", "file/nothing", "file/..", "thumb/nothing", "secret/" + fid, "logout/" + fid, "row/" + fid, fid, "",
                         "doc/%00", "file/' OR 1=1 --"):
                assert (await get(c, path))[0] == 404, path
            async with c.http.get(c.app.url.replace("/ui/", "/ui/x") + f"view/file/{fid}/a.txt") as r:     # without the secret of the page
                assert r.status in (403, 404)
            await c.post("remove", path="/a.txt")
            status, text, _ = await get(c, f"file/{fid}/a.txt")
            assert status == 404 and b"no longer there" in text
    run(go())


def test_a_closed_page_stops_the_download(tmp_path, monkeypatch):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            c.app.vault.chunk_size = 65536
            fid = await put(c, "/a.mp4", os.urandom(200_000))
            running = asyncio.Event()

            async def never(msg_id, progress=None):
                running.set()
                await asyncio.Event().wait()
            monkeypatch.setattr(account.store, "get_blob", never)
            task = asyncio.create_task(get(c, f"file/{fid}/x"))
            await running.wait()
            assert c.app.pieces.tasks
            task.cancel()
            for _ in range(100):
                if not c.app.pieces.tasks and not c.app.pieces.users.total():
                    return
                await asyncio.sleep(0.05)
            raise AssertionError("still fetching")
    run(go())


def test_pieces_stay_encrypted_on_the_phone(tmp_path, monkeypatch):
    data = b"a secret line of text\n" * 9000

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            c.app.vault.chunk_size = 65536
            fid = await put(c, "/a.txt", data)
            asked = count_fetches(account, monkeypatch)
            assert (await get(c, f"file/{fid}/x"))[1] == data
            first = len(asked)
            folder = c.app.kept.folder
            files = [f for f in folder.iterdir()]
            assert first == len(files) == 4 and not any(b"secret line" in f.read_bytes() for f in files)
            c.app.pieces.ready.clear()
            assert (await get(c, f"file/{fid}/x"))[1] == data and len(asked) == first      # from the phone
            c.app.pieces.ready.clear()
            files[0].write_bytes(files[0].read_bytes()[:-5] + b"wrong")                    # damaged on the phone
            assert (await get(c, f"file/{fid}/x"))[1] == data and len(asked) == first + 1
            assert c.app.view_temp() >= len(data)
            c.app.pieces.ready.clear()
            assert not (await c.post("clear_temp"))
            assert c.app.view_temp() == 0 and not list(folder.iterdir())
            assert (await get(c, f"file/{fid}/x"))[1] == data and c.app.view_temp() >= len(data)     # simply loaded again
            monkeypatch.setattr(phone_view_cache, "CAP", 150_000)
            c.app.kept.trim()
            assert sum(f.stat().st_size for f in folder.iterdir()) <= 150_000
            await c.post("remove", path="/a.txt")
            for _ in range(100):
                if not list(folder.iterdir()):
                    break
                await asyncio.sleep(0.05)
            assert not list(folder.iterdir())
    run(go())


def test_errors_say_what_is_wrong(tmp_path, monkeypatch):
    monkeypatch.setattr(phone_view_cache, "OFFLINE", 0.5)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            fid = await put(c, "/a.jpg", picture())
            real = account.store.get_blob

            async def damaged(msg_id, progress=None):
                return (await real(msg_id))[:-1] + b"x"

            async def lost(msg_id, progress=None):
                await asyncio.Event().wait()
            monkeypatch.setattr(account.store, "get_blob", damaged)
            status, text, _ = await get(c, f"file/{fid}/x")
            assert status == 502 and b"damaged on Telegram" in text

            async def empty(msg_id, progress=None):
                return b""
            monkeypatch.setattr(account.store, "get_blob", empty)
            status, text, _ = await get(c, f"file/{fid}/x")
            assert status == 502 and b"damaged on Telegram" in text
            monkeypatch.setattr(account.store, "get_blob", lost)
            c.app.tg.online = False
            status, text, _ = await get(c, f"photo/{fid}")
            assert status == 503 and b"internet connection" in text
            c.app.tg.online = True
            monkeypatch.setattr(account.store, "get_blob", real)
            assert (await get(c, f"photo/{fid}"))[0] == 200                 # and it works again
            with c.app.index.db:
                c.app.index.db.execute("DELETE FROM chunks WHERE fid = ?", (fid,))
            assert (await get(c, f"file/{fid}/x"))[0] == 503
    run(go())


# -------------------------------------------------------------------- thumbnails and what is remembered
def test_thumbnails_are_encrypted_and_gone_after_logout(tmp_path, media):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            fid = await put(c, "/a.jpg", picture())
            data = await thumb(c, fid)
            assert data[:3] == b"\xff\xd8\xff" and max(Image.open(io.BytesIO(data)).size) == 512
            assert fid in (await c.state())["thumbs"]
            await c.post("place", id=fid, at=100, length=1000)
            path, pieces = tmp_path / "files" / "view.db", c.app.kept.folder.parent
            stored = path.read_bytes()
            assert data[100:160] not in stored and b"JFIF" not in stored and list(pieces.glob("*/*"))
            assert not [p for p in (tmp_path / "cache").rglob("*") if p.is_file() and data[100:160] in p.read_bytes()]
            await c.post("logout")
            assert not path.exists() and not pieces.exists()
            assert (await get(c, "thumb/" + fid))[0] == 404
    run(go())


BACK_AND_FORTH = """(async () => {
  const wait = ms => new Promise(r => setTimeout(r, ms)), tab = async name => { document.querySelector(`#nav [data-tab="${name}"]`).click(); await wait(700); };
  const tiles = () => [...document.querySelectorAll(".long .tile")].filter(t => t.getClientRects().length && t.dataset.kind !== "folder");
  const empty = () => tiles().filter(t => !t.querySelector("img")).length, out = [];
  for (const name of ["files", "photos", "files", "photos"]) {
    await tab(name);
    for (let n = 0; n < 40 && (!tiles().length || empty()); n++) await wait(100);
    out.push([name, tiles().length, empty()]);
  }
  return out;
})()"""


@pytest.mark.skipif(not BROWSER, reason="needs Microsoft Edge or Chrome")
def test_a_photo_has_its_picture_in_files_and_in_photos(tmp_path):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            for n in range(4):
                await put(c, f"/{n}.jpg", picture())
            for name, count, empty in await in_page(c.app.url, BACK_AND_FORTH):
                assert count == 4 and not empty, name
    run(go())


def test_thumbnails_that_cannot_be_made(tmp_path, media, monkeypatch):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            no_photo = await put(c, "/no photo.jpg", b"text")
            await thumb(c, no_photo, 404)
            tries = lambda fid: (c.app.notes.db.execute("SELECT tries FROM thumbs WHERE fid = ?", (fid,)).fetchone() or [0])[0]     # noqa: E731
            assert tries(no_photo) == 3                         # never again
            large = await put(c, "/large.jpg", b"0" * (13 * MB))
            text = await put(c, "/a.txt", b"text")
            for fid in (large, text):
                assert "X-Soon" not in (await get(c, "thumb/" + fid))[2]

            photo, real = await put(c, "/photo.jpg", picture()), account.store.get_blob
            row = c.app.row(photo)

            async def lost(msg_id, progress=None):
                raise ConnectionError
            monkeypatch.setattr(account.store, "get_blob", lost)
            for _ in range(5):
                await c.app.store_thumb(photo)
            assert tries(photo) == 0                            # a lost connection says nothing about the file

            async def damaged(msg_id, progress=None):
                return b"x" * 40
            monkeypatch.setattr(account.store, "get_blob", damaged)
            for n in (1, 2, 3):
                assert c.app.notes.thumb(photo) is None and c.app.worth(row)
                await c.app.store_thumb(photo)
                assert tries(photo) == n
            assert c.app.notes.thumb(photo) == b"" and "X-Soon" not in (await get(c, "thumb/" + photo))[2]
            monkeypatch.setattr(account.store, "get_blob", real)

            def full(*_):
                raise sqlite3.OperationalError("database or disk is full")
            other = await put(c, "/other.jpg", picture())
            keep = c.app.notes.keep_thumb
            c.app.notes.keep_thumb = full
            assert (await get(c, "thumb/" + other))[0] == 404
            await asyncio.sleep(0.6)
            c.app.notes.keep_thumb = keep
            assert await thumb(c, other)                        # the maker is still at work
    run(go())


def test_videos_go_to_the_player(tmp_path, media):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            await c.post("mkdir", path="/", name="Films")
            one = await put(c, "/Films/One.mp4", b"1")
            two = await put(c, "/Films/Two.mkv", b"2")
            for name in ("One.srt", "one.en.vtt", "One more.srt", "Two.txt"):
                await put(c, "/Films/" + name, b"1\n00:00:01,000 --> 00:00:02,000\nHello\n")
            await put(c, "/Two.srt", b"in another folder")
            await c.post("place", id=two, at=61.5, length=600)
            assert "error" not in await c.post("play", ids=[one, "gone", two], id=two)
            (_, sent), = [x for x in media.calls if x[0] == "play"]
            assert sent["at"] == 1 and [i["name"] for i in sent["items"]] == ["One.mp4", "Two.mkv"]
            assert sorted(s["name"] for s in sent["items"][0]["subs"]) == ["One.srt", "one.en.vtt"] and not sent["items"][1]["subs"]
            assert [i["from"] for i in sent["items"]] == [0, 61.5]
            async with c.http.get(sent["items"][1]["url"]) as r:
                assert await r.read() == b"2"
            assert json.loads((await get(c, "load/" + two))[1])["at"] == 61.5
            for at in (2, 595):                                 # the start and the end are forgotten
                await c.post("place", id=two, at=100, length=600)
                await c.post("place", id=two, at=at, length=600)
                assert json.loads((await get(c, "load/" + two))[1])["at"] == 0
            assert "no longer there" in (await c.post("play", ids=[one], id="gone"))["error"]
    run(go())


def test_the_clock_turns_white_before_there_is_a_vault(media):
    app = phone_view.View()                                  # the film on the very first page is dark too
    run(app.on_screen(True))
    run(app.on_screen(False))
    assert media.calls == [("screen", True), ("screen", False)]


def test_photos_the_page_cannot_show(tmp_path, monkeypatch):
    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            small = picture()
            status, body, head = await get(c, "photo/" + await put(c, "/a.jpg", small))
            assert (status, body, head["X-Size"], head["Content-Type"]) == (200, small, "600 400", "image/jpeg")
            status, body, head = await get(c, "photo/" + await put(c, "/a.heic", picture(kind="PNG")))
            assert status == 200 and body[:3] == b"\xff\xd8\xff" and head["Content-Type"] == "image/jpeg"
            monkeypatch.setattr(phone_view, "PIXELS", 60_000)               # a huge one is made smaller
            status, body, head = await get(c, "photo/" + await put(c, "/huge.png", picture(kind="PNG")))
            w, h = Image.open(io.BytesIO(body)).size
            assert head["X-Size"] == "600 400" and w * h <= 60_000
            assert (await get(c, "photo/" + await put(c, "/b.heic", b"no")))[0] == 415
            monkeypatch.setattr(phone_view, "PHOTO_MAX", 100)
            assert (await get(c, "photo/" + await put(c, "/c.jpg", small)))[0] == 413
    run(go())


def test_pdf(tmp_path, media):
    pdf = b"%PDF-1.4\n" + b"<< /Type /Page >>\n" * 3

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            fid, locked = await put(c, "/a.pdf", pdf), await put(c, "/b.pdf", pdf + b"/Encrypt")
            part = "?page=2&scale=1.5&x=10&y=20&w=300&h=200"
            assert (await get(c, f"pdf/{fid}{part}"))[0] == 409                     # not open yet
            status, body, _ = await get(c, "pdf/" + fid)
            assert status == 200 and len(json.loads(body)) == 3
            assert not list((c.app.opened / "view").iterdir())                      # no decrypted copy stays
            status, body, _ = await get(c, f"pdf/{fid}{part}")
            assert status == 200 and Image.open(io.BytesIO(body)).size == (300, 200)
            for wrong in ("?page=x", "?page=1&scale=1", part.replace("w=300", "w=-300"), part.replace("w=300", "w=900000"),
                          part.replace("1.5", "nan"), part.replace("1.5", "1e9"), part.replace("x=10", "x=-1")):
                assert (await get(c, f"pdf/{fid}{wrong}"))[0] == 400, wrong
            assert (await get(c, "pdf/" + locked))[0] == 401
            assert (await get(c, "pdf/" + locked, **{"X-Password": "12%2034"}))[0] == 401
            assert (await get(c, "pdf/" + locked, **{"X-Password": "1234"}))[0] == 200
            assert (await get(c, f"pdf/{fid}{part}"))[0] == 409                     # the other one is open now
            await c.post("close_file")
            assert (await get(c, f"pdf/{locked}{part}"))[0] == 409 and not media.pages
            assert (await get(c, "pdf/" + await put(c, "/c.pdf", b"no")))[0] == 415
            assert not list((c.app.opened / "view").iterdir())
    run(go())


# -------------------------------------------------------------------- documents
async def doc(c, fid, status=200, **query):
    async with c.http.get(f"{c.app.url}view/doc/{fid}", params=query) as r:
        assert r.status == status
        return await r.json() if status == 200 else await r.text()


def test_text_in_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(docs, "TEXT", 1000)
    words = "हिंदी और English, line {}\n"
    long = "".join(words.format(i) for i in range(400)) + "ü" * 1500 + "\nend"

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            c.app.vault.chunk_size = 4096
            for name, data, want in (("a.txt", long.encode(), long), ("b.log", b"\xef\xbb\xbf" + long.encode(), long),
                                     ("c.ini", "naïve\n".encode("cp1252") * 300, "naïve\n" * 300)):
                fid, text, at, parts = await put(c, "/" + name, data), "", 0, 0
                while at is not None:
                    r = await doc(c, fid, **{"from": at})
                    text, at, parts = text + r["text"], r["next"], parts + 1
                assert text == want and parts > 1, name
            assert (await doc(c, await put(c, "/d.txt", "नमस्ते".encode("utf-16"))))["text"] == "नमस्ते"
            assert (await doc(c, await put(c, "/e.txt", b"")))["text"] == ""
            assert "not a text file" in await doc(c, await put(c, "/f.txt", b"MZ\x00\x00\x01"), 415)
            fid = await put(c, "/g.json", b'{"a":[1,"\xc3\xbc"]}')
            assert (await doc(c, fid))["text"] == '{\n  "a": [\n    1,\n    "ü"\n  ]\n}'
            assert (await doc(c, fid, plain=1))["text"] == '{"a":[1,"ü"]}'
            assert (await doc(c, await put(c, "/h.json", b'{"a":')))["text"] == '{"a":'
            assert (await doc(c, await put(c, "/i.json", b"[" * 100_000)))["text"].startswith("[[[")
            await doc(c, fid, 400, **{"from": "x"})
    run(go())


def test_only_the_end_of_an_archive_is_fetched(tmp_path, monkeypatch):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("big.bin", os.urandom(900_000))
        z.writestr("../../etc/passwd", b"x")
        z.writestr("folder/", b"")

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            c.app.vault.chunk_size = 65536
            fid = await put(c, "/a.zip", out.getvalue())
            asked = count_fetches(account, monkeypatch)
            r = await doc(c, fid)
            assert (r["count"], r["bytes"], r["files"]) == (2, 900_001, [["../../etc/passwd", 1], ["big.bin", 900_000]])
            assert len(set(asked)) <= 3                             # of 14 pieces
            await doc(c, await put(c, "/b.zip", b"PK nothing"), 415)
            await doc(c, await put(c, "/c.zip", b""), 415)
    run(go())


def test_a_table_is_read_as_far_as_somebody_scrolls(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Money"
    ws.append(["Day", "Amount", None, "Paid"])
    for i in range(450):
        ws.append([date(2026, 1, 1) + timedelta(i), i * 1000.5, None, i % 2 == 0])
        ws.cell(i + 2, 2).number_format = "#,##0.00"
    ws["A1"].font = openpyxl.styles.Font(bold=True)
    wide = book.create_sheet("Wide")
    wide.append(list(range(300)))
    book.create_sheet("Empty")
    out = io.BytesIO()
    book.save(out)

    async def go():
        account = Account()
        async with phone(tmp_path, account) as (c, _):
            await to_drive(c, account)
            fid = await put(c, "/a.xlsx", out.getvalue())
            r = await doc(c, fid)
            assert (r["sheets"], len(r["rows"]), r["end"], r["known"]) == (["Money", "Wide", "Empty"], 200, False, 200)
            assert r["rows"][0][0] == ["Day", "b"] and r["rows"][2] == [["2026-01-02", "n"], ["1,000.50", "n"], "", "FALSE"]
            r = await doc(c, fid, **{"from": 400})
            assert (len(r["rows"]), r["end"], r["known"]) == (51, True, 451)
            r = await doc(c, fid, sheet=1)
            assert len(r["rows"][0]) == 100 and "first 100 columns" in r["note"]
            r = await doc(c, fid, sheet=2)
            assert r["known"] == 0 and r["end"]
            await doc(c, fid, 415, sheet=9)
            await doc(c, fid, 400, sheet="x")
            await doc(c, await put(c, "/b.xlsx", out.getvalue()[:-3000]), 415)
            r = await doc(c, await put(c, "/c.csv", "a;b\n1;x, y\n\"two\nlines\";3\n".encode()))
            assert r["rows"] == [["a", "b"], [["1", "n"], "x, y"], ["two\nlines", ["3", "n"]]]
    run(go())


def make_zip(files: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


W = '<w:document xmlns:w="urn:w" xmlns:r="urn:r" xmlns:a="urn:a"><w:body>{}</w:body></w:document>'


def test_attacks_and_damage(monkeypatch):
    monkeypatch.setattr(docs, "UNPACKED_MAX", 2 * MB)                       # the real limit would need too much memory here
    bomb = make_zip({"word/document.xml": b" " * (2 * MB + 1)})
    many = make_zip({f"{i}": b"" for i in range(10_001)})
    entity = '<!DOCTYPE a [<!ENTITY b "' + "c" * 100 + '">]>'
    for name in ("a.docx", "a.pptx", "a.xlsx"):
        for data in (bomb, many, b"", b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, make_zip({}), make_zip({"a.txt": b"x"}),
                     make_zip({"word/document.xml": entity + W.format(""), "ppt/presentation.xml": entity + "<a/>", "xl/workbook.xml": entity + "<a/>"}),
                     make_zip({"word/document.xml": "<w:document", "ppt/presentation.xml": "<a", "xl/workbook.xml": "<a"})):
            with pytest.raises(Cannot):
                open_document(name, data).get({})
    for data in (b"", b"no", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, bomb):
        with pytest.raises(Cannot):
            open_document("a.xls", data)
    for start, good in (("<?xml version='1.0'?><!-- <!DOCTYPE --><a/>", True), ("<?xml version='1.0'?>\n<!DOCTYPE a><a/>", False),
                        ("<!--" + "x" * 70_000 + "--><!DOCTYPE a><a/>", False), ("<?x <!-- ?><!DOCTYPE a><!-- --><a/>", False)):
        for code in ("utf-8", "utf-16"):
            if good:
                docs.check_xml(start.encode(code)[:65536])
            else:
                with pytest.raises(Cannot):
                    docs.check_xml(start.encode(code)[:65536])


def test_word():
    png = picture(20, 10, "PNG")
    body = ('<w:p><w:pPr><w:pStyle w:val="H1"/></w:pPr><w:r><w:t>Title</w:t></w:r></w:p>'
            '<w:p><w:r><w:t xml:space="preserve">Plain </w:t></w:r><w:r><w:rPr><w:b/><w:i w:val="0"/></w:rPr><w:t>bold</w:t></w:r>'
            '<w:hyperlink r:id="l1"><w:r><w:t>web</w:t></w:r></w:hyperlink><w:hyperlink r:id="l2"><w:r><w:t>script</w:t></w:r></w:hyperlink></w:p>'
            + '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="7"/></w:numPr></w:pPr><w:r><w:t>one</w:t></w:r></w:p>' * 2 +
            '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p><w:r><w:t>cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '<w:p><w:r><w:drawing><a:blip r:embed="p1"/></w:drawing></w:r></w:p><w:p><w:r><w:drawing><a:blip r:embed="p2"/></w:drawing></w:r></w:p>')
    link = '<Relationship Id="{}" Target="{}"{}/>'.format
    d = open_document("a.docx", make_zip({
        "word/document.xml": W.format(body),
        "word/styles.xml": '<s xmlns:w="urn:w"><w:style w:type="paragraph" w:styleId="H1"><w:name w:val="heading 1"/></w:style></s>',
        "word/numbering.xml": '<n xmlns:w="urn:w"><w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="lowerRoman"/>'
                              '<w:lvlText w:val="%1)"/></w:lvl></w:abstractNum><w:num w:numId="7"><w:abstractNumId w:val="1"/></w:num></n>',
        "word/_rels/document.xml.rels": "<r>" + link("l1", "https://example.com", ' TargetMode="External"') + link("l2", "javascript:alert(1)", ' TargetMode="External"')
                                        + link("p1", "media/a.png", "") + link("p2", "media/b.emf", "") + "</r>",
        "word/media/a.png": png, "word/media/b.emf": b"x", "word/media/evil.png": b"<svg onload=alert(1)>"}))
    b = d.get({})["blocks"]
    assert b[0] == {"t": "h", "n": 1, "r": [["Title", ""]]}
    assert b[1]["r"] == [["Plain ", ""], ["bold", "b"], ["web", "", "https://example.com"], ["script", ""]]
    assert [x["m"] for x in b[2:4]] == ["i)", "ii)"]
    assert b[4]["rows"] == [[{"b": [{"t": "p", "r": [["cell", ""]]}], "s": 2}]]
    assert b[5] == {"t": "img", "part": "word/media/a.png"} and b[6]["r"][0][0] == "[Picture]"
    assert d.picture("word/media/a.png") == (png, "image/png")
    for part in ("word/media/evil.png", "word/document.xml", "nothing", "../a"):
        with pytest.raises(Cannot):
            d.picture(part)


def test_markdown():
    r = open_document("a.md", b"# Head\n\nSome **bold *both*** and [link](https://a.b) or [bad](javascript:x)\n- [x] done\n  - two\n\n|a|b|\n|-|-|\n|1|`2`|\n\n<b>x</b>\n").get({})
    assert [b["t"] for b in r["blocks"]] == ["h", "p", "li", "li", "table", "p"]
    assert ["link", "u", "https://a.b"] in r["blocks"][1]["r"] and ["bad", ""] in r["blocks"][1]["r"]
    assert (r["blocks"][2]["m"], r["blocks"][3]["n"]) == ("☑", 1)
    assert r["blocks"][5]["r"] == [["<b>x</b>", ""]]
    open_document("b.md", b"*" * 50_000 + b"\n" + b"[" * 50_000).get({})        # quick, also for nonsense


@pytest.mark.parametrize("v, code, want", [
    (1234567.891, "#,##0.00", "1,234,567.89"), (1234567, "#,##,##0", "12,34,567"), (0.256, "0%", "26%"), (-5, "0;(0)", "(5)"), (5.0, "General", "5"),
    (0.1 + 0.2, "General", "0.3"), (1234.5, "[$₹-4009] #,##0.00", "₹ 1,234.50"), (-1234.5, '"$"#,##0.00_);[Red]("$"#,##0.00)', "($1,234.50)"),
    (12345, "0.00E+00", "1.23E+04"), (1.5, "0.##", "1.5"), (2, "0.##", "2"), (7, "000", "007"), (0, '0;-0;"-"', "-"), (1500000, "0.0,,", "1.5"),
    (12345678, r"[>=10000000]##\,##\,##\,##0;[>=100000]##\,##\,##0;##,##0", "1,23,45,678"), (3, '0 "kg"', "3 kg"), (-0.001, "0.00", "0.00")])
def test_numbers_as_in_excel(v, code, want):
    assert shown_number(v, code) == want


@pytest.mark.parametrize("v, code, want", [
    (datetime(2026, 3, 5, 14, 7, 9), "yyyy-mm-dd", "2026-03-05"), (datetime(2026, 3, 5, 14, 7), "h:mm AM/PM", "2:07 PM"),
    (datetime(2026, 3, 5, 14, 7, 9), "mm:ss", "07:09"), (datetime(2026, 3, 5), "mm-dd-yy", "5 Mar 2026"), (date(2026, 3, 5), "[$-409]d\\-mmm;@", "5-Mar"),
    (time(9, 5), "General", "9:05:00"), (timedelta(hours=30, minutes=2), "[h]:mm:ss", "30:02:00"), (True, "General", "TRUE"), (None, "0", "")])
def test_dates_as_in_excel(v, code, want):
    assert shown(v, code)[0] == want


def old_workbook() -> bytes:
    """The records of an Excel 97 file, without the container that is normally around them."""
    def rec(kind, data):
        return pack("<HH", kind, len(data)) + data

    def words(text, size="B"):
        return pack(f"<{size}B", len(text), 1) + text.encode("utf-16-le")

    def font(weight):
        return rec(0x31, pack("<HHHHHBBBB", 200, 0, 0x7FFF, weight, 0, 0, 0, 0, 0) + words("Arial"))

    def style(font_index, form):
        return rec(0xE0, pack("<HHH", font_index, form, 1) + bytes(14))
    start = rec(0x809, pack("<HHHHII", 0x600, 5, 4000, 1998, 0, 0)) + rec(0x42, pack("<H", 1200)) + rec(0x22, pack("<H", 0)) + font(400) * 4 + font(700) + \
        rec(0x41E, pack("<H", 164) + words("#,##0.00", "H")) + style(0, 0) * 16 + style(5, 0) + style(0, 164) + style(0, 14)
    name = pack("<BB", 0, 0) + words("Old")
    offset = len(start) + 4 + 4 + len(name) + 4
    cells = b"".join(rec(0x204, pack("<HHH", 0, i, 16) + words(t, "H")) for i, t in enumerate(("Name", "Money", "Day", "ठीक")))
    cells += rec(0x204, pack("<HHH", 1, 0, 15) + words("Asha", "H")) + rec(0x203, pack("<HHHd", 1, 1, 17, 1234.5)) + \
        rec(0x203, pack("<HHHd", 1, 2, 18, 46086)) + rec(0x205, pack("<HHHBB", 1, 3, 15, 1, 0)) + rec(0x205, pack("<HHHBB", 1, 4, 15, 7, 1))
    return start + rec(0x85, pack("<I", offset) + name) + rec(0x0A, b"") + rec(0x809, pack("<HHHHII", 0x600, 0x10, 4000, 1998, 0, 0)) + \
        rec(0x200, pack("<IIHHH", 0, 2, 0, 5, 0)) + cells + rec(0x0A, b"")


def test_a_table_from_excel_97():
    pytest.importorskip("xlrd")
    r = open_document("a.xls", old_workbook()).get({})
    assert (r["sheets"], r["known"], r["end"]) == (["Old"], 2, True)
    assert r["rows"][0] == [["Name", "b"], ["Money", "b"], ["Day", "b"], ["ठीक", "b"]]
    assert r["rows"][1] == ["Asha", ["1,234.50", "n"], ["5 Mar 2026", "n"], "TRUE", "#DIV/0!"]
