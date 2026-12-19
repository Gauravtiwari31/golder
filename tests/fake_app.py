"""A pretend Telegram account for the app. Also a way to click through the app without one:

    .venv\\Scripts\\python tests\\fake_app.py            (prints a URL; nothing leaves this PC)

API ID 1234567, API Hash 32 times "a". Phone +910000000000, code 12345, two-step password "two-step".
"""
import asyncio
import sys
import tempfile
from pathlib import Path

from fakes import MemoryStore

from tgvault.session import BadKeys, LoginError, NeedPassword

GOOD_HASH = "a" * 32


class SlowStore(MemoryStore):
    """MemoryStore at roughly home-internet speed."""
    mib_per_second = 0.0

    async def put_blob(self, data, name, caption, progress=None):
        if self.mib_per_second:
            for i in range(1, 21):
                await asyncio.sleep(len(data) / 2**20 / self.mib_per_second / 20)
                if progress:
                    progress(len(data) * i // 20, len(data))
        return await super().put_blob(data, name, caption)


class Account:
    """What lives on Telegram's side; survives app restarts."""
    def __init__(self):
        self.store = SlowStore()
        self.channel_id = 42
        self.logged_in = False
        self.two_step = True
        self.scanned = asyncio.Event()


def session_for(account: Account):
    class FakeSession:
        online = True

        def __init__(self, api_id, api_hash, home):
            self.good = api_hash == GOOD_HASH
            self.phone = ""

        async def connect(self):
            return account.logged_in

        async def qr(self, show):
            if not self.good:
                raise BadKeys("Telegram did not accept this API ID and API Hash.")
            show("tg://login?token=ZmFrZS10b2tlbi1mb3ItdGVzdHMtb25seQ")
            await account.scanned.wait()
            account.scanned.clear()
            self.finish()

        async def send_code(self, phone):
            if phone != "+910000000000":
                raise LoginError("There is no Telegram account on this number.")
            self.phone = phone

        async def sign_in(self, code):
            if code != "12345":
                raise LoginError("That code is not right. Check the newest message from Telegram.")
            self.finish()

        def finish(self):
            if account.two_step:
                raise NeedPassword
            account.logged_in = True

        async def password(self, password):
            if password != "two-step":
                raise LoginError("That is not your two-step password.")
            account.logged_in = True

        async def account(self):
            return "Test Account"

        async def open_store(self, name, channel_id):
            return account.store, account.channel_id

        async def logout(self):
            account.logged_in = False

        async def close(self):
            pass
    return FakeSession


async def main() -> None:
    from tgvault.app import App
    account = Account()
    account.store.mib_per_second = 4
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        app = App(Path(d), session_for(account))
        done = asyncio.Event()
        app.on_quit = done.set
        await app.serve()
        print(app.url, flush=True)
        if len(sys.argv) > 1:
            Path(sys.argv[1]).write_text(app.url)
        await done.wait()
        await app.shutdown()
        print("closed", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
