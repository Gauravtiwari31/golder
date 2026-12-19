"""Telegram login for the app: QR code, phone number, two-step password."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path

from telethon import TelegramClient, errors

from . import NAME
from .store import TelegramStore, open_channel

log = logging.getLogger("tgvault")
QR_SECONDS = 25     # Telegram's tokens live about 30 s


class LoginError(Exception):
    """Shown to the user as is."""


class BadKeys(LoginError):
    pass


class NeedPassword(Exception):
    pass


@contextmanager
def friendly():
    try:
        yield
    except errors.SessionPasswordNeededError:
        raise NeedPassword from None
    except (errors.ApiIdInvalidError, errors.ApiIdPublishedFloodError):
        raise BadKeys("Telegram did not accept this API ID and API Hash. "
                      "Copy both again from my.telegram.org, without spaces.") from None
    except errors.PhoneNumberInvalidError:
        raise LoginError("This phone number is not valid. Start with the country code, like +91.") from None
    except errors.PhoneNumberUnoccupiedError:
        raise LoginError("There is no Telegram account on this number.") from None
    except errors.PhoneNumberBannedError:
        raise LoginError("Telegram has banned this number.") from None
    except (errors.PhoneCodeInvalidError, errors.PhoneCodeEmptyError):
        raise LoginError("That code is not right. Check the newest message from Telegram.") from None
    except errors.PhoneCodeExpiredError:
        raise LoginError("That code has expired. Send a new one.") from None
    except errors.PasswordHashInvalidError:
        raise LoginError("That is not your two-step password.") from None
    except errors.FloodWaitError as e:
        raise LoginError(f"Too many attempts. Telegram asks you to wait {max(1, round(e.seconds / 60))} min.") from None


class TelegramSession:
    def __init__(self, api_id: int, api_hash: str, home: Path):
        # Retry forever: the drive must come back by itself after sleep or lost wifi.
        self.client = TelegramClient(str(home / "tg"), api_id, api_hash, flood_sleep_threshold=120,
                                     connection_retries=None, retry_delay=3,
                                     device_model=NAME, app_version="0.1.1")
        self.client.parse_mode = None
        self.phone = ""

    @property
    def online(self) -> bool:
        return self.client.is_connected()

    async def connect(self) -> bool:
        """Returns True if already logged in. Waits for the internet if there is none."""
        with friendly():
            await self.client.connect()
            return await self.client.is_user_authorized()

    async def qr(self, show) -> None:
        """Calls show(url) for every fresh code, returns once the phone has confirmed."""
        with friendly():
            login = await self.client.qr_login()
            while True:
                show(login.url)
                try:
                    await login.wait(QR_SECONDS)
                    return
                except TimeoutError:
                    await login.recreate()

    async def send_code(self, phone: str) -> None:
        with friendly():
            await self.client.send_code_request(phone)
            self.phone = phone

    async def sign_in(self, code: str) -> None:
        with friendly():
            await self.client.sign_in(self.phone, code)

    async def password(self, password: str) -> None:
        with friendly():
            await self.client.sign_in(password=password)

    async def account(self) -> str:
        me = await self.client.get_me()
        return " ".join(x for x in (me.first_name, me.last_name) if x) or me.username or str(me.id)

    async def open_store(self, name: str, channel_id: int | None) -> tuple[TelegramStore, int]:
        if channel_id:
            try:
                chan, cid = await open_channel(self.client, name, channel_id, create=False)
                await self.client.get_messages(chan, limit=1)       # a deleted channel fails here
                return TelegramStore(self.client, chan), cid
            except (errors.ChannelInvalidError, errors.ChannelPrivateError, SystemExit):
                log.warning("the saved vault channel is gone, looking for one named %r", name)
        # A new computer finds the vault by the channel's name. Vaults from the first version are called tgvault.
        for title in dict.fromkeys((name, NAME, "tgvault")):
            try:
                chan, cid = await open_channel(self.client, title, None, create=False)
                return TelegramStore(self.client, chan), cid
            except SystemExit:
                pass
        chan, cid = await open_channel(self.client, name, None, create=True)
        return TelegramStore(self.client, chan), cid

    async def logout(self) -> None:
        await self.client.log_out()

    async def close(self) -> None:
        await self.client.disconnect()
