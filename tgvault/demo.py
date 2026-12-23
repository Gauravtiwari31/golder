"""A demo without a Telegram account. Pieces go to a folder on this phone instead of a channel.

Anyone can open it from the first screen. App store reviewers need it too: they cannot receive a login code.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .store import Entry, MissingMessage
from .vault import VaultError

ROOM = 200 * 2**20
SPEED = 8 * 2**20            # bytes a second, like a phone's connection, so that progress and Cancel can be seen
NOTE = "This is a demo. Files stay on this phone and are deleted when you leave the demo. Nothing is sent to Telegram."
WELCOME = ("Welcome to the Golder demo.\n\nThis file was encrypted and stored like any other file in Golder. Try to open it, "
           "rename it, save it to the phone or upload one of your own files.\n\nIn the real app the encrypted pieces go to a "
           "private channel in your own Telegram account.\n")


class DemoStore:
    """The Store of store.py, with files instead of messages. They stay when Android stops the app, for example
    while the file picker is open."""
    def __init__(self, folder: Path):
        self.folder, self.msgs = folder, {}
        folder.mkdir(parents=True, exist_ok=True)
        for f in folder.glob("*.json"):
            try:
                text, when, size = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:              # cut off when the app was stopped: the message was never sent
                continue
            self.msgs[int(f.stem)] = Entry(int(f.stem), text, datetime.fromtimestamp(when, timezone.utc), size)
        self.last = max(self.msgs, default=0)

    async def _add(self, text: str, data: bytes | None = None) -> int:
        self.last += 1
        msg = self.msgs[self.last] = Entry(self.last, text, datetime.now(timezone.utc), None if data is None else len(data))

        def save():
            if data is not None:
                (self.folder / str(msg.msg_id)).write_bytes(data)
            (self.folder / f"{msg.msg_id}.json").write_text(json.dumps([text, msg.date.timestamp(), msg.size]), encoding="utf-8")
        await asyncio.to_thread(save)
        return msg.msg_id

    async def put_blob(self, data: bytes, name: str, caption: str, progress=None) -> int:
        if sum(m.size or 0 for m in self.msgs.values()) + len(data) > ROOM:
            raise VaultError(f"The demo has room for {ROOM // 2**20} MB")
        for part in range(1, 11):
            await asyncio.sleep(len(data) / SPEED / 10)
            if progress:
                progress(len(data) * part // 10, len(data))
        return await self._add(caption, data)

    async def put_text(self, text: str) -> int:
        return await self._add(text)

    async def get_blob(self, msg_id: int, progress=None) -> bytes:
        try:
            return await asyncio.to_thread((self.folder / str(msg_id)).read_bytes)
        except FileNotFoundError:
            raise MissingMessage(msg_id) from None

    async def sizes(self, msg_ids: list[int]) -> dict[int, int | None]:
        return {i: self.msgs[i].size if i in self.msgs else None for i in msg_ids}

    async def delete(self, msg_ids: list[int]) -> None:
        for i in msg_ids:
            self.msgs.pop(i, None)
            (self.folder / f"{i}.json").unlink(missing_ok=True)
            (self.folder / str(i)).unlink(missing_ok=True)

    async def scan(self, after: int = 0):
        for i in sorted(i for i in self.msgs if i > after):
            yield self.msgs[i]


class DemoSession:
    """The parts of TelegramSession that are used after the login."""
    online = True

    def __init__(self, folder: Path):
        self.store = DemoStore(folder)

    async def account(self) -> str:
        return "Demo"

    async def open_store(self, name: str, channel_id: int | None):
        return self.store, 1

    async def logout(self) -> None:
        shutil.rmtree(self.store.folder, ignore_errors=True)

    async def close(self) -> None:
        pass
