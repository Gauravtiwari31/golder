"""Storage backend. The vault only talks to the `Store` interface, so tests can use a fake."""
from __future__ import annotations

import asyncio
import io
import logging
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import AsyncIterator, Protocol

from telethon import TelegramClient, errors, functions, types

log = logging.getLogger("tgvault")


@dataclass
class Entry:
    msg_id: int
    text: str          # caption or message text ("" if none)
    date: datetime     # UTC, set by Telegram
    size: int | None   # document size; None for text messages


class MissingMessage(Exception):
    pass


class Store(Protocol):
    async def put_blob(self, data: bytes, name: str, caption: str, progress=None) -> int: ...
    async def put_text(self, text: str) -> int: ...
    async def get_blob(self, msg_id: int, progress=None) -> bytes: ...
    async def sizes(self, msg_ids: list[int]) -> dict[int, int | None]: ...
    async def delete(self, msg_ids: list[int]) -> None: ...
    def scan(self, after: int = 0) -> AsyncIterator[Entry]: ...   # oldest first, only ids above `after`


async def with_retry(call, tries: int = 6):
    """call() must build a NEW coroutine each time (a half-read stream can't be resent)."""
    for attempt in range(1, tries + 1):
        try:
            return await call()
        except errors.FloodError as e:              # FLOOD_WAIT and FLOOD_PREMIUM_WAIT (free-tier throttle)
            if attempt == tries:
                raise
            wait = getattr(e, "seconds", 30) + 1
            log.warning("flood wait: sleeping %ss", wait)
            await asyncio.sleep(wait)
        except (errors.ServerError, OSError) as e:  # 5xx, timeouts, dropped connections
            if attempt == tries:
                raise
            wait = min(60, 2 ** attempt) + random.random()
            log.warning("transient error %r, retrying in %.0fs", e, wait)
            await asyncio.sleep(wait)


PART_KB = 512  # Telethon sends parts one by one and picks 128 KB for files <= 100 MB;
               # 512 KB (the max) = 4x fewer round trips per chunk.


class TelegramStore:
    def __init__(self, client: TelegramClient, channel):
        self.client = client
        self.chan = channel

    async def put_blob(self, data: bytes, name: str, caption: str, progress=None) -> int:
        """progress(sent, total) is optional; it starts over when an attempt is retried."""
        extra = {"progress_callback": progress} if progress else {}

        def upload():
            stream = io.BytesIO(data)               # fresh stream on every attempt
            return self.client.upload_file(stream, part_size_kb=PART_KB, file_size=len(data), file_name=name,
                                           **extra)
        handle = await with_retry(upload)
        # separate retry: if only the send fails, the uploaded parts are reused, not re-sent
        msg = await with_retry(lambda: self.client.send_file(self.chan, handle, caption=caption,
                                                             force_document=True))
        return msg.id

    async def put_text(self, text: str) -> int:
        msg = await with_retry(lambda: self.client.send_message(self.chan, text, link_preview=False))
        return msg.id

    async def get_blob(self, msg_id: int, progress=None) -> bytes:
        """progress(received, total) is optional, as in put_blob."""
        extra = {"progress_callback": progress} if progress else {}
        # Fetch the message right before downloading: file references expire after a while.
        msg = await with_retry(lambda: self.client.get_messages(self.chan, ids=msg_id))
        if msg is None or msg.file is None:
            raise MissingMessage(msg_id)
        return await with_retry(lambda: self.client.download_file(
            msg, bytes, part_size_kb=PART_KB, file_size=msg.file.size, **extra))

    async def sizes(self, msg_ids: list[int]) -> dict[int, int | None]:
        msgs = await with_retry(lambda: self.client.get_messages(self.chan, ids=msg_ids))
        return {i: (m.file.size if m is not None and m.file else None) for i, m in zip(msg_ids, msgs)}

    async def delete(self, msg_ids: list[int]) -> None:
        if msg_ids:
            await with_retry(lambda: self.client.delete_messages(self.chan, msg_ids))

    async def scan(self, after: int = 0) -> AsyncIterator[Entry]:
        # Telethon rests a second between pages of a long list. Someone waits for the news, so not then.
        async for m in self.client.iter_messages(self.chan, reverse=True, min_id=after,
                                                 wait_time=0 if after else None):
            yield Entry(m.id, m.message or "", m.date, m.file.size if m.file else None)


async def connect(api_id: int, api_hash: str, home: Path) -> TelegramClient:
    client = TelegramClient(str(home / "tg"), api_id, api_hash, flood_sleep_threshold=120)
    client.parse_mode = None    # captions are machine data, never markdown
    await client.start()        # first run asks for phone, login code (+ 2FA password)
    return client


async def open_channel(client: TelegramClient, name: str, channel_id: int | None, create: bool):
    """Return (input_peer, channel_id). Creates a private channel when allowed."""
    if channel_id:
        try:
            return await client.get_input_entity(types.PeerChannel(channel_id)), channel_id
        except ValueError:
            pass                # not in this session's entity cache yet: look through dialogs
    async for d in client.iter_dialogs():
        e = d.entity
        if isinstance(e, types.Channel) and e.creator and (
                e.id == channel_id if channel_id else e.title == name):
            return await client.get_input_entity(e), e.id
    if channel_id or not create:
        raise SystemExit("vault channel not found on this account: run `tgvault init`")
    res = await client(functions.channels.CreateChannelRequest(
        title=name, about="tgvault storage. Do not post here.", broadcast=True))
    channel = res.chats[0]
    return await client.get_input_entity(channel), channel.id
