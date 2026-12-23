"""The phone app on this computer, already logged in to a pretend account that holds a folder of sample files:

    .venv\\Scripts\\python tests\\fake_phone.py <folder> [port]

A file many.txt in the folder with a number in it adds that many small files, to test long lists.
Open the printed address at a phone's size. Changes to ui/ need only a reload. The test build for Android uses
prepare() too, see android/app/src/debug.
"""
import asyncio
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from aiohttp import web
from fake_app import GOOD_HASH, Account, session_for

from tgvault import system
from tgvault.crypto import b64e, chunk_aad, new_header, seal
from tgvault.drive import DriveVault
from tgvault.index import Index
from tgvault.vault import P, commit_aad, header_record

PASSPHRASE = "correct horse battery"


class FakeMedia:
    """Media.java with Pillow and ffmpeg. PDF pages are only drawn as a pretend page with the right number."""
    def __init__(self):
        self.calls, self.pages = [], []

    @staticmethod
    def jpeg(image, side: int = 512) -> bytes:
        out = io.BytesIO()
        image.thumbnail((side, side))
        image.convert("RGB").save(out, "JPEG", quality=85)
        return out.getvalue()

    def thumbOfPhoto(self, data):
        from PIL import Image, ImageOps
        try:
            return self.jpeg(ImageOps.exif_transpose(Image.open(io.BytesIO(data))))
        except OSError:
            return None

    def thumbOfVideo(self, url):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1", "-i", url, "-frames:v", "1", "-vf", "scale=512:-2", "-f", "image2pipe",
                            "-c:v", "mjpeg", "-"], capture_output=True)
        return r.stdout or None

    def thumbOfPdf(self, data):
        return self.jpeg(self.draw(0, 512)) if self.count(data) else None

    def thumbOfUri(self, uri, mime):
        return None

    # ---------------------------------------------------------------- PDF
    @staticmethod
    def count(data: bytes) -> int:
        return len(re.findall(rb"/Type\s*/Page\b", data)) if data.startswith(b"%PDF") else 0

    @staticmethod
    def draw(page: int, width: int):
        from PIL import Image, ImageDraw, ImageFont
        image = Image.new("RGB", (width, width * 842 // 595), "white")
        pen, unit = ImageDraw.Draw(image), width / 595
        pen.text((60 * unit, 60 * unit), f"Page {page + 1}", "black", ImageFont.load_default(24 * unit))
        for line in range(45):
            pen.text((60 * unit, (107 + line * 15) * unit), f"Line {line + 1}. Pretend text of the computer preview.", "black",
                     ImageFont.load_default(11 * unit))
        return image

    def openPdf(self, path, password):
        data = Path(path).read_bytes()
        Path(path).unlink()
        if b"/Encrypt" in data and password != "1234":
            return "password"
        self.pages = [[595, 842]] * self.count(data)
        return json.dumps(self.pages) if self.pages else "broken"

    def pdfPart(self, page, scale, x, y, width, height):
        full = self.draw(page, round(595 * scale))
        return self.jpeg(full.crop((x, y, x + width, y + height)), 5000)

    def closePdf(self):
        self.pages = []

    # ---------------------------------------------------------------- photos and the player
    def sizeOfPhoto(self, data):
        from PIL import Image
        try:
            w, h = Image.open(io.BytesIO(data)).size
            return f"{w} {h}"
        except OSError:
            return None

    def smaller(self, data, pixels):
        from PIL import Image, ImageOps
        try:
            image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        except OSError:
            return None
        w, h = image.size
        return self.jpeg(image, int(max(w, h) * min(1, (pixels / w / h) ** .5)))

    def play(self, text):
        self.calls.append(("play", json.loads(text)))

    def screen(self, black):
        self.calls.append(("screen", black))


async def _fill(store, key: bytes, folder: Path, home: Path) -> None:
    index = Index(home / "seed.db")
    vault = DriveVault(store, index, key, 4 * 2**20, 2)
    for p in sorted(folder.rglob("*")):
        where = "/" + p.relative_to(folder).as_posix()
        if p.is_dir():
            await vault.mkdir(where)
            continue
        with p.open("rb") as f:
            async def read(n: int) -> bytes:
                return f.read(n)
            await vault.write(where, read, None, p.stat().st_mtime)
    await vault.close()
    index.close()
    (home / "seed.db").unlink()
    if (folder / "many.txt").exists():
        await _many(store, key, int((folder / "many.txt").read_text()))


async def _many(store, key: bytes, count: int) -> None:
    """A folder with a very long list. vault.write() reads the whole index for each file, that would take too long."""
    for i in range(count):
        fid, data = uuid.uuid4().hex, b"%d" % i
        await store.put_blob(seal(key, data, chunk_aad(fid, 0)), "x", f"{P}:c:{fid}:0")
        meta = {"fid": fid, "path": f"/Many/Report {i}.{('pdf', 'jpg', 'mp3', 'docx', 'zip')[i % 5]}", "size": len(data),
                "mtime": 1.6e9 + i * 20_000, "sha256": hashlib.sha256(data).hexdigest(), "chunk_size": 4 * 2**20, "n": 1, "ts": 1}
        await store.put_text(f"{P}:commit:{fid}:{b64e(seal(key, json.dumps(meta).encode(), commit_aad(fid)))}")


def prepare(home: Path, account: Account, folder: Path, mib_per_second: float = 6) -> None:
    """Fills the account and leaves `home` as after a login, with the passphrase remembered."""
    home.mkdir(parents=True, exist_ok=True)
    (home / "index.db").unlink(missing_ok=True)         # the pretend account starts new every time
    header, key = new_header(PASSPHRASE, n=2**14)

    async def go():
        await account.store.put_text(header_record(header))
        await _fill(account.store, key, folder, home)
    asyncio.run(go())
    system.save_key(home, key)
    (home / "config.toml").write_text(f'api_id = 1234567\napi_hash = "{GOOD_HASH}"\nvault_name = "Golder"\nchunk_mib = 4\nworkers = 2\n')
    account.logged_in = True
    fast = account.store.get_blob

    async def slow(msg_id: int, progress=None) -> bytes:
        data = await fast(msg_id)
        for part in range(1, 11):
            await asyncio.sleep(len(data) / 2**20 / mib_per_second / 10)
            if progress:
                progress(len(data) * part // 10, len(data))
        return data
    account.store.get_blob = slow
    account.store.mib_per_second = mib_per_second


async def main(folder: Path, port: int) -> None:
    from test_phone import FakeNative

    from tgvault import android, phone, phone_view
    from tgvault import app as app_mod
    for name in ("save_key", "load_key", "forget_key", "keep_local"):
        setattr(system, name, getattr(android, name))
    app_mod.Mount = android.Mount
    phone_view.make_media = FakeMedia
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        root, account = Path(d), Account()
        native = FakeNative(root)
        native.pick = lambda where: app.picked(["picked.txt"], where, True)
        (root / "picked.txt").write_text("Chosen in the pretend file picker.\n" * 100)
        android.set_native(native)
        await asyncio.to_thread(prepare, root / "files", account, folder)
        app = phone.PhoneApp(root / "files", root / "cache", native, session_for(account))
        app.ui_token = f"dev{port}"                     # the address stays the same after a restart
        site = web.TCPSite
        app_mod.web.TCPSite = lambda runner, host, _: site(runner, host, port)
        await app.serve()
        print(app.url, flush=True)
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 0))
