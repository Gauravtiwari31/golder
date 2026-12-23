"""Opening files inside the phone app: streaming, thumbnails, documents. A part of PhoneApp (phone.py)."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import shutil
import sqlite3
import time
import uuid
from collections import OrderedDict, deque
from pathlib import PurePosixPath
from urllib.parse import unquote

from aiohttp import web
from cryptography.exceptions import InvalidTag

from . import phone_view_docs as docs
from .app import SECURE, Refused
from .crypto import open_sealed, seal
from .phone_view_cache import Gone, Incomplete, Kept, Offline, Pieces
from .store import MissingMessage
from .vault import VaultError

log = logging.getLogger("tgvault")
MB = 2**20
SLICE = 256 * 1024              # sent at once, so that a closed page is noticed soon
THUMB = 512                     # pixels
THUMB_MAX = 12 * MB             # a bigger file is not fetched only for its thumbnail
THUMB_ROOM = 200 * MB           # all thumbnails together
TRIES = 3                       # a file that seems damaged is not fetched again and again for its thumbnail
PHOTO_MAX = 80 * MB
PIXELS = 20_000_000             # a bigger photo is made smaller first, or the page runs out of memory
PDF_MAX = 300 * MB
PART_PIXELS = 12_000_000        # of one picture of a PDF page

PHOTOS = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "jfif": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp",
          "bmp": "image/bmp", "avif": "image/avif", "ico": "image/x-icon", "heic": "image/heic", "heif": "image/heif",
          "dng": "image/x-adobe-dng"}
VIDEOS = {"mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/quicktime", "mkv": "video/x-matroska", "webm": "video/webm",
          "3gp": "video/3gpp", "3g2": "video/3gpp2", "ts": "video/mp2t", "m2ts": "video/mp2t", "mts": "video/mp2t",
          "avi": "video/x-msvideo", "flv": "video/x-flv", "mpg": "video/mpeg", "mpeg": "video/mpeg"}
AUDIO = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "m4b": "audio/mp4", "aac": "audio/aac", "ogg": "audio/ogg", "oga": "audio/ogg",
         "opus": "audio/ogg", "wav": "audio/wav", "flac": "audio/flac", "amr": "audio/amr", "weba": "audio/webm"}
PAGE_SHOWS = {"jpg", "jpeg", "jfif", "png", "gif", "webp", "bmp", "avif", "ico"}
# Shown as text and never run: this address also holds the vault.
TEXTS = {"txt", "md", "csv", "json", "xml", "html", "htm", "xhtml", "svg", "js", "mjs", "css", "py", "log", "srt", "vtt"}
FILE = SECURE | {"Content-Security-Policy": "default-src 'none'; sandbox"}


def ending(name: str) -> str:
    return PurePosixPath(name).suffix[1:].lower()


def content_type(name: str) -> str:
    e = ending(name)
    return PHOTOS.get(e) or VIDEOS.get(e) or AUDIO.get(e) or ("text/plain" if e in TEXTS else "application/octet-stream")


def make_media():
    """Media.java, or None on a computer."""
    try:
        from com.chaquo.python import Python
        from java import jclass
    except ImportError:
        return None
    return jclass("app.golder.Media")(Python.getPlatform().getApplication())


class Notes:
    """What the viewers remember about files, by file id: thumbnails (encrypted) and how far a video was watched."""
    def __init__(self, path, key: bytes):
        self.path, self.key = path, key
        self.db = sqlite3.connect(path)
        self.db.executescript("""PRAGMA secure_delete = ON;
            CREATE TABLE IF NOT EXISTS thumbs (fid TEXT PRIMARY KEY, used REAL NOT NULL, tries INTEGER NOT NULL, data BLOB);
            CREATE TABLE IF NOT EXISTS places (fid TEXT PRIMARY KEY, time REAL NOT NULL, at REAL NOT NULL);""")

    def thumb(self, fid: str) -> bytes | None:
        """b"" when there cannot be one, None when it is worth a try."""
        row = self.db.execute("SELECT data, used, tries FROM thumbs WHERE fid = ?", (fid,)).fetchone()
        if row is None or row[0] is None:
            return b"" if row and row[2] >= TRIES else None
        try:
            data = open_sealed(self.key, row[0], f"thumb:{fid}".encode())
        except InvalidTag:                          # from another vault
            return None
        if row[1] < time.time() - 86400:            # once a day is enough to know which ones are old
            with self.db:
                self.db.execute("UPDATE thumbs SET used = ? WHERE fid = ?", (time.time(), fid))
        return data

    def keep_thumb(self, fid: str, data: bytes) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO thumbs VALUES (?, ?, 0, ?)",
                            (fid, time.time(), seal(self.key, data, f"thumb:{fid}".encode())))
            total, = self.db.execute("SELECT SUM(LENGTH(data)) FROM thumbs").fetchone()
            if (total or 0) > THUMB_ROOM:
                self.db.execute("DELETE FROM thumbs WHERE fid IN (SELECT fid FROM thumbs ORDER BY used LIMIT 500)")

    def no_thumb(self, fid: str, tries: int = 1) -> None:
        with self.db:
            self.db.execute("INSERT INTO thumbs VALUES (?, ?, ?, NULL) ON CONFLICT (fid) DO UPDATE SET tries = tries + ?",
                            (fid, time.time(), tries, tries))

    def place(self, fid: str) -> float:
        row = self.db.execute("SELECT at FROM places WHERE fid = ?", (fid,)).fetchone()
        return row[0] if row else 0

    def keep_place(self, fid: str, at: float) -> None:
        with self.db:
            if at > 0:
                self.db.execute("INSERT OR REPLACE INTO places VALUES (?, ?, ?)", (fid, time.time(), at))
            else:
                self.db.execute("DELETE FROM places WHERE fid = ?", (fid,))
            self.db.execute("DELETE FROM places WHERE fid NOT IN (SELECT fid FROM places ORDER BY time DESC LIMIT 1000)")

    def close(self) -> None:
        self.db.close()


class View:
    notes: Notes | None = None
    pieces: Pieces | None = None
    media = None
    maker: asyncio.Task | None = None

    # ---------------------------------------------------------------- with the vault
    def unlocked(self, key: bytes) -> None:
        super().unlocked(key)
        self.close_view()
        self.media = self.media or make_media()
        self.kept = Kept(self.store, self.opened.parent / "pieces", key)
        self.vault.store = self.kept
        self.pieces = Pieces(self.vault, self.kept, lambda: self.tg is not None and self.tg.online)
        self.notes = Notes(self.home / "view.db", key)
        self.asked: deque[str] = deque(maxlen=80)       # thumbnails the page waits for, newest last
        self.made: deque[str] = deque(maxlen=60)
        self.making = ""
        self.read_docs: OrderedDict = OrderedDict()
        self.encodings: dict[str, str] = {}
        self.doc_lock = asyncio.Lock()
        self.maker = asyncio.create_task(self.make_thumbs())

    def close_view(self) -> None:
        if self.maker:
            self.maker.cancel()
        if self.pieces:
            self.pieces.close()
        if self.notes:
            self.notes.close()
        self.maker = self.pieces = self.notes = None

    async def shutdown(self) -> None:
        self.close_view()
        await super().shutdown()

    async def view_logout(self) -> None:
        """Forget everything kept about this account's files."""
        if self.notes:
            path, folder = self.notes.path, self.kept.folder.parent
            self.close_view()
            path.unlink(missing_ok=True)
            await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)

    def view_state(self) -> dict:
        return {"thumbs": list(self.made)}

    def row(self, fid: str):
        row = self.index.db.execute("SELECT * FROM files WHERE fid = ? AND status = 'complete'", (fid,)).fetchone() \
            if self.pieces and self.index else None
        if row is None:
            raise web.HTTPNotFound(text="This file is no longer there. It may have been deleted on another device.", headers=SECURE)
        return row

    # ---------------------------------------------------------------- answers
    async def get_view(self, request: web.Request, what: str) -> web.StreamResponse:
        """GET .../view/<what>. An error is a short text for the person."""
        kind, _, rest = what.partition("/")
        handler = getattr(self, "view_" + kind, None) if kind in ("file", "thumb", "load", "photo", "pdf", "doc") else None
        if handler is None:
            raise web.HTTPNotFound()
        fid = rest.split("/")[0]
        try:
            return await handler(request, self.row(fid))
        except Gone:
            return web.Response(status=499)             # nobody reads it
        except (Offline, ConnectionError):
            return problem(503, "No connection to Telegram. Check the internet connection and try again.")
        except docs.Cannot as e:
            return problem(415, str(e))
        except Incomplete as e:
            return problem(503, str(e))
        except (VaultError, MissingMessage) as e:
            log.warning("cannot show %s: %r", fid, e)
            return problem(502, "This file is damaged on Telegram and cannot be shown.")

    @staticmethod
    def gone(request: web.Request):
        return lambda: request.transport is None or request.transport.is_closing()

    async def view_file(self, request: web.Request, row) -> web.StreamResponse:
        """The content, or the part a player asks for."""
        size, name = row["size"], PurePosixPath(row["path"]).name
        head = FILE | {"Accept-Ranges": "bytes", "Content-Type": content_type(name)}
        if head["Content-Type"] == "text/plain":
            head["Content-Type"] += "; charset=utf-8"
        start, end, status = 0, size, 200
        try:
            part = request.http_range
            asked = part.start is not None or part.stop is not None
        except ValueError:                              # several parts, or nonsense: the whole file is a right answer
            asked = False
        if asked:
            start = part.start or 0
            start = max(0, size + start) if start < 0 else start
            end = size if part.stop is None else min(part.stop, size)
            if start >= size:
                return web.Response(status=416, headers=FILE | {"Content-Range": f"bytes */{size}"})
            status, head["Content-Range"] = 206, f"bytes {start}-{end - 1}/{size}"
        head["Content-Length"] = str(end - start)
        answer = web.StreamResponse(status=status, headers=head)
        if request.method == "HEAD" or start == end:
            await answer.prepare(request)
            return answer
        stream = self.pieces.read(row, start, end, self.gone(request))
        try:                                            # an error before the first byte still has a text
            data = await anext(stream)
            await answer.prepare(request)
            while data is not None:
                for i in range(0, len(data), SLICE):
                    await answer.write(data[i:i + SLICE])
                data = await anext(stream, None)
        except (Offline, VaultError, MissingMessage) as e:
            if not answer.prepared:
                raise
            log.warning("cut off %s: %r", row["fid"], e)
            if request.transport:
                request.transport.close()               # the length is wrong, so the player knows
        except ConnectionResetError:
            raise Gone from None                        # closed, or jumped to another place
        finally:
            await stream.aclose()
        return answer

    async def view_load(self, request: web.Request, row) -> web.Response:
        """How far a file that is being opened has come, and where somebody stopped the last time."""
        return web.json_response(self.pieces.progress(row) | {"at": self.notes.place(row["fid"])}, headers=SECURE)

    # ---------------------------------------------------------------- photos
    async def view_photo(self, request: web.Request, row) -> web.Response:
        """A photo the page can show: other formats and huge ones are made into a JPEG first. X-Size: as stored."""
        e = ending(row["path"])
        if row["size"] > PHOTO_MAX:
            return problem(413, "This picture is too large to show here. Open it with another app.")
        data = await self.pieces.all(row, self.gone(request))
        head, kind = dict(FILE), PHOTOS.get(e, "image/svg+xml")
        if self.media and e != "svg":
            size = str(await asyncio.to_thread(self.media.sizeOfPhoto, data) or "")
            w, h = map(int, size.split() or (0, 0))
            if e not in PAGE_SHOWS or w * h > PIXELS and e != "gif":
                data, kind = as_bytes(await asyncio.to_thread(self.media.smaller, data, PIXELS)), "image/jpeg"
                if not data:
                    return problem(415, "This picture cannot be shown. It is damaged or in a format this phone does not know.")
            head["X-Size"] = size
        return web.Response(body=data, content_type=kind, headers=head)

    async def on_screen(self, black: bool) -> None:
        self.media = self.media or make_media()             # the film on the first page asks before any vault is open
        if self.media:
            await asyncio.to_thread(self.media.screen, bool(black))

    # ---------------------------------------------------------------- videos
    async def on_play(self, ids: list, id: str) -> None:
        """Opens the player with `id` out of the videos `ids`."""
        self.need("ready")
        rows = [r for i in ids[:500] if (r := self.index.db.execute(
            "SELECT * FROM files WHERE fid = ? AND status = 'complete'", (str(i),)).fetchone())]
        at = next((n for n, r in enumerate(rows) if r["fid"] == id), None)
        if at is None or self.media is None:
            raise Refused("This file is no longer there. It may have been deleted on another device.")
        rows = rows[max(0, at - 50):at + 51]
        texts: dict[str, list] = {}                     # folder -> subtitle files
        for r in self.index.db.execute("SELECT fid, path FROM files WHERE status = 'complete' AND"
                                       " (lower(substr(path, -4)) = '.srt' OR lower(substr(path, -4)) = '.vtt') ORDER BY path"):
            texts.setdefault(r["path"].rpartition("/")[0], []).append(r)
        items = []
        for r in rows:
            folder, _, name = r["path"].rpartition("/")
            stem = PurePosixPath(name).stem.casefold()
            items.append({"fid": r["fid"], "name": name, "url": self.address(r), "load": f"{self.url}view/load/{r['fid']}",
                          "from": self.notes.place(r["fid"]),
                          "subs": [{"url": self.address(s), "name": s["path"].rpartition("/")[2]} for s in texts.get(folder, [])
                                   if (s["path"].rpartition("/")[2].casefold() + ".").startswith(stem + ".")][:20]})
        at = next(n for n, r in enumerate(rows) if r["fid"] == id)
        await asyncio.to_thread(self.media.play, json.dumps({"at": at, "items": items}))

    async def on_place(self, id: str, at: float, length: float) -> None:
        """Where somebody stopped. The start and the end are not worth remembering."""
        if self.notes:
            self.notes.keep_place(id, 0 if at < 5 or at > length - max(5, length * .02) else at)

    def open_elsewhere(self, fid: str) -> None:
        if self.stage == "ready" and (row := self.index.db.execute("SELECT path FROM files WHERE fid = ?", (fid,)).fetchone()):
            self.background_open = asyncio.create_task(self.on_fetch(row["path"], "open"))

    # ---------------------------------------------------------------- PDF
    pdf = ""                                            # the file that is open in Media.java

    async def view_pdf(self, request: web.Request, row) -> web.Response:
        """Without a page: opens the file and answers with the sizes of its pages. Otherwise a part of a page as a picture."""
        if self.media is None:
            return problem(415, "PDF files cannot be shown here. Open this one with another app.")
        q = request.query
        if "page" in q:
            try:
                page, scale = int(q["page"]), float(q["scale"])
                x, y, w, h = (int(q[k]) for k in "xywh")
            except (KeyError, ValueError):
                raise web.HTTPBadRequest() from None
            if not (0 < w * h <= PART_PIXELS and w > 0 and 0 < scale <= 40 and x >= 0 and y >= 0):
                raise web.HTTPBadRequest()
            if self.pdf != row["fid"]:                  # another one was opened, or the app was started again
                return problem(409, "This file has to be opened again.")
            data = as_bytes(await asyncio.to_thread(self.media.pdfPart, page, scale, x, y, w, h))
            return web.Response(body=data, content_type="image/jpeg", headers=FILE) if data else problem(415, "This page cannot be shown.")
        if row["size"] > PDF_MAX:
            return problem(413, "This PDF is too large to show here. Open it with another app.")
        path = self.opened / "view" / uuid.uuid4().hex
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("wb") as f:
                await self.pieces.all(row, self.gone(request), f.write)
            self.pdf = ""
            answer = str(await asyncio.to_thread(self.media.openPdf, str(path), unquote(request.headers.get("X-Password", ""))))
        finally:                                        # Media.java has deleted it already, this is for errors
            path.unlink(missing_ok=True)
        if answer == "password":
            return problem(401, "This PDF is protected with a password.")
        if answer == "old":
            return problem(415, "This PDF is protected with a password. This version of Android can only open it with another app.")
        if answer == "broken":
            return problem(415, docs.BROKEN)
        self.pdf = row["fid"]
        return web.Response(text=answer, content_type="application/json", headers=SECURE)

    def view_temp(self) -> int:
        """Bytes that "Clear temporary files" in the settings frees here, see phone_jobs.py."""
        try:
            return self.kept.size() if self.pieces else 0
        except OSError:                                     # one was deleted while counting
            return 0

    async def view_clear_temp(self) -> None:
        await asyncio.to_thread(self.kept.clear)

    async def on_close_file(self) -> None:
        """The viewer was closed: nothing decrypted stays longer than needed."""
        self.pdf = ""
        self.read_docs.clear()
        if self.media:
            await asyncio.to_thread(self.media.closePdf)

    # ---------------------------------------------------------------- documents
    async def view_doc(self, request: web.Request, row) -> web.Response:
        """JSON for the page, or with ?part= a picture out of the document."""
        name, q, fid = PurePosixPath(row["path"]).name, request.query, row["fid"]
        e, gone = ending(name), self.gone(request)
        if e in ("zip", "jar", "apk"):
            file = io.BufferedReader(Remote(self.pieces, row, gone), 64 * 1024)
            return answer_json(await asyncio.to_thread(docs.list_zip, file, row["size"]))
        try:
            start = max(0, int(q.get("from", 0)))
            int(q.get("sheet", 0))
            if e not in ("xlsx", "xlsm", "xls", "csv", "tsv", "docx", "pptx") and not (e == "md" and "plain" not in q):
                return answer_json(await self.text(row, e, start, "plain" in q, gone))
            doc = self.read_docs.get((fid, e))
            if doc is None:
                doc = await self.open_document(row, name, e, gone)
                self.read_docs[fid, e] = doc
                while len(self.read_docs) > 2:
                    self.read_docs.popitem(last=False)
            if part := q.get("part"):
                if not hasattr(doc, "picture"):
                    raise web.HTTPNotFound()
                data, kind = await asyncio.to_thread(doc.picture, part)
                return web.Response(body=data, content_type=kind, headers=FILE)
            async with self.doc_lock:                   # a workbook reads on from where it stopped
                return answer_json(await asyncio.to_thread(get_part, doc, q))
        except ValueError:
            raise web.HTTPBadRequest() from None

    async def open_document(self, row, name: str, e: str, gone):
        if row["size"] > docs.FILE_MAX and e not in ("csv", "tsv", "md"):
            raise docs.Cannot("This document is too large to show here. Open it with another app.")
        if row["size"] <= docs.FILE_MAX:
            data = await self.pieces.all(row, gone)
        else:
            data = b"".join([bytes(d) async for d in self.pieces.read(row, 0, docs.FILE_MAX, gone)])
        doc = await asyncio.to_thread(docs.open_document, name, data)
        if row["size"] > docs.FILE_MAX:
            doc.note = "Only the first 30 MB are shown."
        return doc

    async def text(self, row, e: str, start: int, plain: bool, gone) -> dict:
        """A part of a text that ends at a line. `next` is where the next one starts."""
        size, fid = row["size"], row["fid"]
        if e == "json" and not plain and size <= 2 * MB:
            pretty = await asyncio.to_thread(docs.pretty_json, await self.pieces.all(row, gone))
            if pretty is not None:
                return {"type": "text", "text": pretty, "next": None, "pretty": True}

        async def part(a: int, b: int) -> bytes:
            return b"".join([bytes(d) async for d in self.pieces.read(row, a, b, gone, ahead=False)])
        if fid not in self.encodings:
            self.encodings[fid] = docs.guess(await part(0, 65536))
        code = self.encodings[fid]
        if code == "utf-16":
            whole = await part(0, 2 * MB)
            return {"type": "text", "text": whole.decode(code, "replace"), "next": None, "note": "Only the first 2 MB are shown." if size > 2 * MB else ""}
        end = min(size, start + docs.TEXT)
        data = docs.cut_text(await part(start, end), end == size)
        after = start + len(data)
        return {"type": "text", "text": data.decode(code if start == 0 or code != "utf-8-sig" else "utf-8", "replace"),
                "next": after if after < size else None}

    # ---------------------------------------------------------------- thumbnails
    async def view_thumb(self, request: web.Request, row) -> web.Response:
        """Answers at once: the page has few connections. When a missing one is ready, its id is in state.thumbs."""
        fid = row["fid"]
        data = self.notes.thumb(fid)
        if data:
            return web.Response(body=data, content_type="image/jpeg", headers=SECURE)
        soon = data is None and self.worth(row)
        if soon and fid not in self.asked and fid != self.making:
            self.asked.append(fid)
        raise web.HTTPNotFound(headers={"X-Soon": "1"} if soon else None)

    def worth(self, row) -> bool:
        e = ending(row["path"])
        if self.media is None or not row["size"] or not (e in PHOTOS or e in VIDEOS or e == "pdf"):
            return False
        if row["size"] <= THUMB_MAX:
            return True
        chunks = self.index.chunks(row["fid"])          # already here, for example because it was just opened
        if e in VIDEOS:                                 # only its index is needed, in the first piece or in the last
            chunks = [chunks[0], chunks[-1]]
        elif row["size"] > PHOTO_MAX:
            return False
        return all(self.kept.has(c["msg_id"]) for c in chunks)

    async def make_thumbs(self) -> None:
        """One at a time, and only while no viewer waits for something."""
        while True:
            await asyncio.sleep(0.05 if self.asked else 0.3)
            if not self.asked or self.pieces.tasks:
                continue
            fid = self.making = self.asked.pop()
            try:
                await self.store_thumb(fid)
            except sqlite3.Error as e:                  # the phone may be full
                log.warning("thumbnail not kept: %r", e)
            finally:
                self.making = ""

    async def store_thumb(self, fid: str) -> None:
        try:
            row = self.row(fid)
            data = await self.make_thumb(row)
        except (web.HTTPNotFound, Offline, Incomplete, OSError):       # OSError: also a lost connection
            return                                      # another time
        except Exception as e:                          # perhaps damaged on Telegram
            log.warning("no thumbnail for %s: %r", fid, e)
            self.notes.no_thumb(fid)
            return
        if data:
            self.notes.keep_thumb(fid, data)
            self.made.append(fid)
        elif ending(row["path"]) not in VIDEOS:         # the whole file was there, so it is no real picture
            self.notes.no_thumb(fid, TRIES)
        elif self.tg.online:                            # a video is read in parts, any of them may have failed
            self.notes.no_thumb(fid)

    async def make_thumb(self, row) -> bytes:
        e, fid = ending(row["path"]), row["fid"]
        if e in VIDEOS:
            if row["size"] <= THUMB_MAX:
                async for _ in self.pieces.read(row):   # then the reader below does not wait for Telegram
                    pass
            return as_bytes(await asyncio.to_thread(self.media.thumbOfVideo, self.address(row)))
        data = await self.pieces.all(row)
        if e == "pdf":
            return as_bytes(await asyncio.to_thread(self.media.thumbOfPdf, data))
        return as_bytes(await asyncio.to_thread(self.media.thumbOfPhoto, data))

    def address(self, row) -> str:
        return f"{self.url}view/file/{row['fid']}/x"

    async def uploaded(self, uri: str, node) -> None:
        """Called after a file from this phone was stored, while `uri` can still be read (for thumbnails)."""
        e = ending(node.name)
        if self.media is None or not node.size or not (e in PHOTOS or e in VIDEOS or e in AUDIO or e == "pdf"):
            return
        notes = self.notes
        data = as_bytes(await asyncio.to_thread(self.media.thumbOfUri, uri, content_type(node.name) if e != "pdf" else "application/pdf"))
        if data and notes is self.notes:                # else: made from the stored file when somebody looks
            notes.keep_thumb(node.fid, data)
            self.made.append(node.fid)


class Remote(io.RawIOBase):
    """A file of the vault for code that runs in a thread and jumps about, such as zipfile."""
    def __init__(self, pieces: Pieces, row, gone):
        self.pieces, self.row, self.gone, self.at = pieces, row, gone, 0
        self.loop = asyncio.get_running_loop()

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, to: int, whence: int = 0) -> int:
        self.at = max(0, to + (0, self.at, self.row["size"])[whence])
        return self.at

    def tell(self) -> int:
        return self.at

    def readinto(self, into) -> int:
        async def go() -> bytes:
            return b"".join([bytes(d) async for d in self.pieces.read(self.row, self.at, self.at + len(into), self.gone, ahead=False)])
        data = asyncio.run_coroutine_threadsafe(go(), self.loop).result()
        into[:len(data)] = data
        self.at += len(data)
        return len(data)


def get_part(doc, q) -> dict:
    try:
        return doc.get(q)
    except docs.Cannot:
        raise
    except Exception as e:                              # damaged further inside
        raise docs.Cannot(docs.BROKEN) from e


def answer_json(data: dict) -> web.Response:
    return web.json_response(data, headers=SECURE, dumps=lambda d: json.dumps(d, ensure_ascii=False, separators=(",", ":")))


def problem(status: int, message: str) -> web.Response:
    return web.Response(status=status, text=message, headers=SECURE)


def as_bytes(array) -> bytes:
    """A Java byte[] or null."""
    return b"" if array is None else bytes(array)


# -------------------------------------------------------------------- called from PlayerActivity.java, on its own thread
def place(fid: str, at: float, length: float) -> None:
    from . import phone
    asyncio.run_coroutine_threadsafe(phone._app.on_place(fid, at, length), phone._loop)


def open_elsewhere(fid: str) -> None:
    from . import phone
    phone._loop.call_soon_threadsafe(phone._app.open_elsewhere, fid)
