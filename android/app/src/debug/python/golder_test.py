"""Only in the test build: a pretend Telegram account, unless the file `real` exists in the app's folder.
With a folder `samples` there, the account already holds these files and the app opens without a login, and "Upload"
takes them again, without the file picker. A file `picker` brings the real file picker back. With a file `forget`,
"Upload" takes everything five times and the account keeps nothing of it, to see how much memory the app itself needs."""
import os
import time
from pathlib import Path

began = time.monotonic()

from fake_app import Account, session_for

home = Path(os.environ["HOME"])
if (home / "real").exists():
    raise ImportError("use the real Telegram")
account = Account()
if (home / "samples").is_dir():
    from fake_phone import prepare
    prepare(home / "tgvault", account, home / "samples")
    account.store.mib_per_second = 1.5
    if not (home / "picker").exists():
        from tgvault.phone_jobs import Jobs

        async def on_pick(self, path):
            files = sorted(p for p in (home / "samples").iterdir() if p.is_file())
            if (home / "forget").exists():
                files *= 5
                keep = account.store.put_blob

                async def put_blob(*args):
                    msg_id = await keep(*args)
                    account.store.blobs[msg_id] = b""
                    return msg_id
                account.store.put_blob = put_blob
            self.picked([p.as_uri() for p in files], path, True, [{"name": p.name, "size": p.stat().st_size} for p in files])
        Jobs.on_pick = on_pick
else:
    account.store.mib_per_second = 2
session_class = session_for(account)


def timed(cls, name):
    """What the start spends its time on, for the log (python.stdout)."""
    real = getattr(cls, name)
    if name.startswith("__"):
        def run(self, *args):
            t = time.monotonic()
            real(self, *args)
            print(f"start: {cls.__name__} {1000 * (time.monotonic() - t):.0f} ms")
    else:
        async def run(self, *args):
            t = time.monotonic()
            try:
                return await real(self, *args)
            finally:
                print(f"start: {name} {1000 * (time.monotonic() - t):.0f} ms, at {time.monotonic() - began:.2f} s")
    setattr(cls, name, run)


from tgvault.phone import PhoneApp  # noqa: E402

for step in ("__init__", "serve", "open_vault"):
    timed(PhoneApp, step)
print(f"start: test data {1000 * (time.monotonic() - began):.0f} ms (only in the test build)")
