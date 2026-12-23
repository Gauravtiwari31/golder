"""A small WebDAV server over a DriveVault. rclone (or Windows itself) mounts it as a drive.

It only listens on 127.0.0.1, and every URL starts with a random token made at each start, so other
local users and web pages cannot reach the files.
"""
from __future__ import annotations

import logging
import mimetypes
import time
import unicodedata
import uuid
from collections import Counter
from datetime import datetime, timezone
from email.utils import formatdate, parsedate_to_datetime
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET

from aiohttp import web

from . import NAME
from .drive import DriveVault, Node, norm
from .vault import VaultError

log = logging.getLogger("tgvault")

ALLOW = "OPTIONS, GET, HEAD, PUT, DELETE, MKCOL, MOVE, COPY, PROPFIND, PROPPATCH, LOCK, UNLOCK"
DAV_HEADERS = {"DAV": "1, 2", "MS-Author-Via": "DAV", "Allow": ALLOW}
WRITE_SLICE = 256 * 1024
LOCK_SECONDS = 3600
CLEANUP_SECONDS = 30        # a DELETE this soon after a failed PUT is the client cleaning up, see do_delete
# Telegram publishes no total limit, but a drive must show one. (Windows ignores this in basic mode and
# shows the size of C:, which is one reason the app asks for full mode first.)
SHOWN_SIZE = 2**50
ET.register_namespace("D", "DAV:")
ET.register_namespace("Z", "urn:schemas-microsoft-com:")


def el(parent, tag, text=None):
    e = ET.SubElement(parent, "{DAV:}" + tag)
    e.text = text
    return e


def xml_response(root, status=207, headers=None) -> web.Response:
    body = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return web.Response(status=status, body=body, headers=headers,
                        content_type="application/xml", charset="utf-8")


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DavServer:
    """`get_vault()` returns the open DriveVault, or None while locked. `get_limit()` returns the
    biggest file the mounted drive can handle, or None. `nfc`: store new names with composed accents."""

    def __init__(self, get_vault, prefix: str, get_limit=lambda: None, nfc: bool = False):
        self.nfc = nfc
        self.get_vault, self.get_limit = get_vault, get_limit
        self.prefix = prefix.rstrip("/")            # e.g. /d/<token>/Golder
        self.locks: dict[str, tuple[str, float]] = {}   # path -> (token, expires)
        self.putting: Counter[str] = Counter()          # uploads that run now
        self.put_failed: dict[str, float] = {}          # path -> when

    async def handle(self, request: web.Request) -> web.StreamResponse:
        if request.method != "PUT":
            return await self.answer(request)
        key, status = self.put_key(request), 500
        self.putting[key] += 1
        try:
            resp = await self.answer(request)
            status = resp.status
            return resp
        finally:                                        # also when the upload is cancelled
            self.putting[key] -= 1
            self.putting += Counter()                   # forget the zeros
            now = time.monotonic()
            self.put_failed = {p: t for p, t in self.put_failed.items() if p != key and now - t < CLEANUP_SECONDS}
            if status >= 400:
                self.put_failed[key] = now

    @staticmethod
    def put_key(request: web.Request) -> str:
        return unicodedata.normalize("NFC", unquote(request.rel_url.raw_path))

    async def answer(self, request: web.Request) -> web.StreamResponse:
        if request.method == "OPTIONS":
            return web.Response(headers=DAV_HEADERS)
        method = getattr(self, "do_" + request.method.lower(), None)
        if method is None:
            return web.Response(status=405, headers=DAV_HEADERS)
        if not self.inside(request.rel_url.raw_path):
            return web.Response(status=404)         # Windows also probes the parent folders
        vault = self.get_vault()
        if vault is None:
            return web.Response(status=503, text="vault is locked")
        try:
            path = self.local_path(request.rel_url.raw_path)
            return await method(request, vault, path)
        except VaultError as e:
            log.warning("%s %s: %s", request.method, request.rel_url.raw_path.removeprefix(self.prefix), e)
            return web.Response(status=409, text=str(e))
        except OSError as e:                        # Telegram unreachable after all retries
            log.warning("%s failed: %r", request.method, e)
            return web.Response(status=503, text=str(e))
        except Exception as e:                      # e.g. logged out from another device
            log.exception("%s failed", request.method)
            return web.Response(status=500, text=type(e).__name__)

    def inside(self, raw: str) -> bool:
        return raw == self.prefix or raw.startswith(self.prefix + "/")

    def local_path(self, raw: str) -> str:
        if not self.inside(raw):
            raise VaultError("outside the drive")
        path = norm(unquote(raw[len(self.prefix):]))
        if self.nfc and self.get_vault().stat(path) is None:
            path = unicodedata.normalize("NFC", path)       # but an old file keeps the name it has
        return path

    def href(self, node: Node) -> str:
        path = quote(node.path)
        return self.prefix + (path if not node.is_dir or path == "/" else path + "/")

    # ---------- listing ----------
    async def do_propfind(self, request, v: DriveVault, path):
        await request.read()
        depth = request.headers.get("Depth", "infinity")
        if depth == "infinity":
            return web.Response(status=403, text="use Depth: 0 or 1")
        node = v.stat(path)
        if node is None:
            return web.Response(status=404)
        root = ET.Element("{DAV:}multistatus")
        for n in [node] + (v.children(path) if depth == "1" and node.is_dir else []):
            self.add_props(root, n, v.totals()[1] if n is node else None)
        return xml_response(root)

    def add_props(self, root, n: Node, used: int | None = None) -> None:
        resp = el(root, "response")
        el(resp, "href", self.href(n))
        stat = el(resp, "propstat")
        prop = el(stat, "prop")
        el(prop, "displayname", n.name or NAME)
        kind = el(prop, "resourcetype")
        if n.is_dir:
            el(kind, "collection")
            if used is not None:
                el(prop, "quota-used-bytes", str(used))
                el(prop, "quota-available-bytes", str(max(0, SHOWN_SIZE - used)))
        else:
            el(prop, "getcontentlength", str(n.size))
            el(prop, "getcontenttype", content_type(n))
            el(prop, "getlastmodified", formatdate(n.mtime, usegmt=True))
            el(prop, "creationdate", iso(n.mtime))
            el(prop, "getetag", etag(n))
        entry = el(el(prop, "supportedlock"), "lockentry")
        el(el(entry, "lockscope"), "exclusive")
        el(el(entry, "locktype"), "write")
        el(stat, "status", "HTTP/1.1 200 OK")

    # ---------- read ----------
    async def do_head(self, request, v, path):
        return await self.do_get(request, v, path)

    async def do_get(self, request, v: DriveVault, path):
        node = v.stat(path)
        if node is None:
            return web.Response(status=404)
        if node.is_dir:
            return web.Response(status=405, headers=DAV_HEADERS)
        headers = {"Accept-Ranges": "bytes", "ETag": etag(node), "Content-Type": content_type(node),
                   "Last-Modified": formatdate(node.mtime, usegmt=True), "Cache-Control": "no-cache"}
        start, end, status = 0, node.size, 200
        try:
            r = request.http_range
        except ValueError:
            r = slice(None)
        if (r.start, r.stop) != (None, None) and request.headers.get("If-Range", etag(node)) == etag(node):
            start = max(0, node.size + r.start) if (r.start or 0) < 0 else (r.start or 0)
            end = node.size if r.stop is None else min(r.stop, node.size)
            if start >= node.size or start >= end:
                return web.Response(status=416, headers={"Content-Range": f"bytes */{node.size}"})
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end - 1}/{node.size}"
        resp = web.StreamResponse(status=status, headers=headers)
        resp.content_length = end - start
        if request.method == "HEAD" or start == end:
            await resp.prepare(request)
            return resp
        # Fetch the first piece before sending headers, so a missing chunk is a clean error.
        pieces = v.open(node, start, end)
        first = await anext(pieces)
        await resp.prepare(request)
        try:
            await self.send(resp, first)
            async for data in pieces:
                await self.send(resp, data)
            await resp.write_eof()
        except ConnectionError:                     # the reader closed early: normal for previews
            pass
        except Exception:                           # too late for an error status: cut the connection
            log.exception("download of %s stopped", path)
            if request.transport:
                request.transport.abort()
        return resp

    @staticmethod
    async def send(resp, data) -> None:
        for i in range(0, len(data), WRITE_SLICE):
            await resp.write(data[i:i + WRITE_SLICE])

    # ---------- write ----------
    async def do_put(self, request, v: DriveVault, path):
        if "Content-Range" in request.headers:
            return web.Response(status=400, text="partial PUT is not supported")
        size, limit = request.content_length, self.get_limit()
        if limit and size and size > limit:
            v.refuse(path, size, f"Over {limit // 10**6} MB, too big for basic mode")
            return web.Response(status=413, headers={"Connection": "close"})
        existed = v.stat(path) is not None
        mtime = None
        if oc := request.headers.get("X-OC-Mtime"):     # rclone sends the original time this way
            try:
                mtime = float(oc)
            except ValueError:
                pass
        if size == 0:
            v.touch(path, mtime)
        else:
            async def read(n: int) -> bytes:
                buf = bytearray()
                while len(buf) < n:
                    part = await request.content.read(n - len(buf))
                    if not part:
                        break
                    buf += part
                return bytes(buf)
            await v.write(path, read, size, mtime)
        headers = {"ETag": etag(v.stat(path))}
        if mtime is not None:
            headers["X-OC-Mtime"] = "accepted"
        return web.Response(status=204 if existed else 201, headers=headers)

    async def do_mkcol(self, request, v: DriveVault, path):
        if await request.read():
            return web.Response(status=415)
        if v.stat(path):
            return web.Response(status=405, headers=DAV_HEADERS)
        await v.mkdir(path)
        return web.Response(status=201)

    async def do_delete(self, request, v: DriveVault, path):
        if v.stat(path) is None:
            return web.Response(status=404)
        # rclone sends DELETE after every PUT that failed, to remove a half-written file. Here nothing is ever
        # half-written: what it would delete is the older version. An error is right for a real delete too: the
        # user sees it and can try again.
        key = self.put_key(request)
        failed = time.monotonic() - self.put_failed.get(key, float("-inf")) < CLEANUP_SECONDS
        if v.index.latest(path) and (key in self.putting or failed):
            raise VaultError("the upload of a newer version did not finish, so the older version is kept")
        await v.remove(path)
        self.locks.pop(path, None)
        return web.Response(status=204)

    async def do_move(self, request, v: DriveVault, path):
        return await self.transfer(request, v, path, copy=False)

    async def do_copy(self, request, v: DriveVault, path):
        return await self.transfer(request, v, path, copy=True)

    async def transfer(self, request, v: DriveVault, src, copy: bool):
        dst = self.local_path(urlsplit(request.headers.get("Destination", "")).path)
        node, there = v.stat(src), v.stat(dst)
        if node is None:
            return web.Response(status=404)
        if there and src != dst and request.headers.get("Overwrite", "T").upper() == "F":
            return web.Response(status=412)
        if not copy:
            await v.rename(src, dst)
        elif node.is_dir:
            return web.Response(status=501, text="copy the files one by one")
        elif node.size == 0:
            v.touch(dst, node.mtime)
        else:
            await v.write(dst, reader(v.open(node)), node.size, node.mtime)
        return web.Response(status=204 if there else 201)

    # ---------- what Windows insists on ----------
    async def do_proppatch(self, request, v: DriveVault, path):
        node = v.stat(path)
        if node is None:
            return web.Response(status=404)
        try:
            tree = ET.fromstring(await request.read())
        except ET.ParseError:
            return web.Response(status=400)
        root = ET.Element("{DAV:}multistatus")
        resp = el(root, "response")
        el(resp, "href", self.href(node))
        stat = el(resp, "propstat")
        prop = el(stat, "prop")
        for p in tree.iterfind(".//{DAV:}prop/*"):
            ET.SubElement(prop, p.tag)
            if p.tag.endswith(("}Win32LastModifiedTime", "}lastmodified", "}getlastmodified")) and not node.is_dir:
                if (when := parse_time(p.text)) is not None:
                    await v.set_mtime(path, when)
        el(stat, "status", "HTTP/1.1 200 OK")
        return xml_response(root)

    # One user, one drive: locks are handed out so Windows and Office are happy, not enforced.
    async def do_lock(self, request, v: DriveVault, path):
        await request.read()
        token, expires = self.locks.get(path, ("", 0.0))
        if expires < time.time():
            token = f"opaquelocktoken:{uuid.uuid4()}"
        now = time.time()
        self.locks = {p: x for p, x in self.locks.items() if x[1] > now} | {path: (token, now + LOCK_SECONDS)}
        created = v.stat(path) is None
        if created:
            v.touch(path)
        root = ET.Element("{DAV:}prop")
        active = el(el(root, "lockdiscovery"), "activelock")
        el(el(active, "locktype"), "write")
        el(el(active, "lockscope"), "exclusive")
        el(active, "depth", "0")
        el(active, "timeout", f"Second-{LOCK_SECONDS}")
        el(el(active, "locktoken"), "href", token)
        el(el(active, "lockroot"), "href", self.prefix + quote(path))
        return xml_response(root, 201 if created else 200, {"Lock-Token": f"<{token}>"})

    async def do_unlock(self, request, v, path):
        self.locks.pop(path, None)
        return web.Response(status=204)


def etag(n: Node) -> str:
    return f'"{n.fid or "empty"}"'


def content_type(n: Node) -> str:
    return mimetypes.guess_type(n.name)[0] or "application/octet-stream"


def parse_time(text: str | None) -> float | None:
    text = (text or "").strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).timestamp()
    except (ValueError, TypeError):
        return None


def reader(pieces):
    """Turn an async generator of byte pieces into `await read(n)`."""
    buf = bytearray()

    async def read(n: int) -> bytes:
        while len(buf) < n:
            piece = await anext(pieces, None)
            if piece is None:
                break
            buf.extend(piece)
        out = bytes(buf[:n])
        del buf[:n]
        return out
    return read
