"""Test doubles: MemoryStore (a Store without Telegram) + FakeClient (Telethon-shaped)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from telethon import errors

from tgvault.store import Entry, MissingMessage


class MemoryStore:
    def __init__(self):
        self.msgs: dict[int, Entry] = {}
        self.blobs: dict[int, bytes] = {}
        self.next_id = 1
        self.fail_after: int | None = None   # put_blob raises once this many blobs went up
        self.blob_puts = 0

    def _add(self, text: str, blob: bytes | None = None) -> int:
        mid, self.next_id = self.next_id, self.next_id + 1
        self.msgs[mid] = Entry(mid, text, datetime.now(timezone.utc), None if blob is None else len(blob))
        if blob is not None:
            self.blobs[mid] = blob
        return mid

    async def put_blob(self, data, name, caption, progress=None):
        await asyncio.sleep(0)               # yield like real network I/O
        if self.fail_after is not None and self.blob_puts >= self.fail_after:
            raise ConnectionError("injected network failure")
        self.blob_puts += 1
        return self._add(caption, bytes(data))

    async def put_text(self, text):
        return self._add(text)

    async def get_blob(self, msg_id, progress=None):
        if msg_id not in self.blobs:
            raise MissingMessage(msg_id)
        return self.blobs[msg_id]

    async def sizes(self, msg_ids):
        return {i: (self.msgs[i].size if i in self.msgs else None) for i in msg_ids}

    async def delete(self, msg_ids):
        for i in msg_ids:
            self.msgs.pop(i, None)
            self.blobs.pop(i, None)

    async def scan(self, after=0):
        for mid in sorted(i for i in self.msgs if i > after):
            yield self.msgs[mid]


class FakeClient:
    """Answers the Telethon calls TelegramStore makes (kwarg names: see test_telethon_contract)."""

    def __init__(self, flood_upload: bool = False, flood_send: bool = False):
        self.flood_upload, self.flood_send = flood_upload, flood_send
        self.uploads = []                    # (file_name, data, part_size_kb, file_size)
        self.sent = []                       # (file_name, caption, force_document)
        self.messages = {}
        self.next_id = 100

    def _msg(self, text, data=None):
        mid, self.next_id = self.next_id, self.next_id + 1
        file = SimpleNamespace(size=len(data)) if data is not None else None
        self.messages[mid] = SimpleNamespace(id=mid, message=text, date=datetime.now(timezone.utc),
                                             file=file, data=data)
        return self.messages[mid]

    async def upload_file(self, file, *, part_size_kb=None, file_size=None, file_name=None):
        if self.flood_upload:                # read part of the stream, then fail
            self.flood_upload = False
            file.read(10)
            raise errors.FloodWaitError(request=None, capture=0)
        data = file.read()
        self.uploads.append((file_name, data, part_size_kb, file_size))
        return SimpleNamespace(name=file_name, data=data)

    async def send_file(self, entity, file, *, caption=None, force_document=False):
        if self.flood_send:
            self.flood_send = False
            raise errors.FloodWaitError(request=None, capture=0)
        self.sent.append((file.name, caption, force_document))
        return self._msg(caption, file.data)

    async def send_message(self, entity, text, *, link_preview=True):
        return self._msg(text)

    async def get_messages(self, entity, *, ids):
        if isinstance(ids, list):
            return [self.messages.get(i) for i in ids]
        return self.messages.get(ids)

    async def download_file(self, input_location, file=None, *, part_size_kb=None, file_size=None, **extra):
        assert file is bytes and part_size_kb == 512 and file_size == len(input_location.data)
        assert set(extra) <= {"progress_callback"} and None not in extra.values()
        if extra:
            extra["progress_callback"](file_size, file_size)
        return input_location.data

    async def delete_messages(self, entity, message_ids):
        for i in message_ids:
            self.messages.pop(i, None)

    async def iter_messages(self, entity, *, reverse=False, min_id=0, wait_time=None):
        for mid in sorted((i for i in self.messages if i > min_id), reverse=not reverse):
            yield self.messages[mid]
