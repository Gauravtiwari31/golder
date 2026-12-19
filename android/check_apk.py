"""python android/check_apk.py <apk>: the engine is inside, the pretend account is not."""
import io
import sys
import zipfile

names = []
with zipfile.ZipFile(sys.argv[1]) as z:
    for n in z.namelist():
        names.append(n)
        if n.endswith(".imy"):
            names += zipfile.ZipFile(io.BytesIO(z.read(n))).namelist()
for want in ("tgvault/phone.", "tgvault/vault.", "tgvault/ui/phone.js", "tgvault/ui/index.html", "cryptg.", "telethon/__init__."):
    assert any(n.startswith(want) for n in names), f"missing: {want}"
assert not any("golder_test" in n or "fake_app" in n for n in names), "test code inside"
print("ok")
