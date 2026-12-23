"""python android/check_apk.py <apk or aab>: the engine is inside, the pretend account is not, and every library works
on phones with 16 KB memory pages (Google Play asks for this)."""
import io
import struct
import sys
import zipfile

names, small, hidden = [], [], []


def page_size(elf: bytes) -> int:
    """The smallest alignment of the parts that are loaded into memory."""
    wide = elf[4] == 2
    start, = struct.unpack_from("<Q" if wide else "<I", elf, 32 if wide else 28)
    step, count = struct.unpack_from("<HH", elf, 54 if wide else 42)
    parts = [start + i * step for i in range(count)]
    return min(struct.unpack_from("<Q" if wide else "<I", elf, p + (48 if wide else 28))[0]
               for p in parts if struct.unpack_from("<I", elf, p)[0] == 1)


def look(archive: zipfile.ZipFile) -> None:
    for n in archive.namelist():
        names.append(n)
        data = archive.read(n) if n.endswith((".imy", ".so", ".dex")) else b""
        if n.endswith("ui/phone/game.js") or b"play.notwork.world" in data:
            hidden.append(n)
        if data[:4] == b"PK\x03\x04":
            look(zipfile.ZipFile(io.BytesIO(data)))
        elif data[:4] == b"\x7fELF" and page_size(data) < 16384:
            small.append(n)


with zipfile.ZipFile(sys.argv[1]) as z:
    look(z)
for want in ("tgvault/phone.", "tgvault/vault.", "tgvault/demo.", "tgvault/ui/phone/files.js", "tgvault/ui/index.html", "cryptg.",
             "telethon/__init__.", "tgvault/ui/phone/jobs.js", "tgvault/ui/phone/icons.svg",
             "tgvault/ui/phone/tour_film.js", "tgvault/ui/phone/tour_voice.opus", "tgvault/ui/phone/tour_music.opus", "openpyxl/__init__.", "xlrd/__init__."):
    assert any(n.startswith(want) for n in names), f"missing: {want}"
assert not any("golder_test" in n or "fake_app" in n or "fake_phone" in n for n in names), "test code inside"
assert any(n.endswith(".so") for n in names) and not small, f"not ready for 16 KB pages: {small}"
if sys.argv[1].endswith(".aab"):         # Google Play does not allow hidden features
    assert not hidden, f"built without -Pplay: {hidden}"
else:
    assert len(hidden) == 2, f"built with -Pplay: {hidden}"
print("ok")
