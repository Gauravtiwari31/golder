# Golder

Golder turns your own Telegram account into a drive on your computer. Copy a file to the drive, and Golder encrypts it on your machine and stores it in a private Telegram channel that only you can see.

It works on Windows (as a drive letter, such as `T:`), on macOS (as a folder, `~/Golder`) and on Android (as an app). All of them can open the same files.

**[Download for Windows (Golder.exe)](https://github.com/Gauravtiwari31/golder/releases/latest/download/Golder.exe)** · **[Download for Android (Golder.apk)](https://github.com/Gauravtiwari31/golder/releases/latest/download/Golder.apk)** · **[Install on macOS](SETUP.md#2b-install-on-macos)** · **[Setup guide](SETUP.md)**

<img src="docs/app.jpg" alt="The Golder window showing a mounted drive, one upload in progress and the settings" width="330"> <img src="docs/android.jpg" alt="The Golder Android app showing two folders, a table, a photo and a video" width="250">

*The apps with demo data: macOS layout and Android.*

> **Project status:** early version. Windows and Android have been used with a real Telegram account. The macOS version is new and has not been confirmed on a real Mac yet. If something breaks, please [open an issue](https://github.com/Gauravtiwari31/golder/issues).

## What it does

- **Works like a normal drive.** Copy, open, rename and delete files in Explorer or Finder.
- **Encrypts everything.** File contents, names and folder paths are encrypted with AES-256-GCM before they leave your computer.
- **Handles large files.** Files are split into 32 MB pieces, so a file can be bigger than Telegram's 2 GB limit.
- **Finishes interrupted uploads.** If you quit or lose the connection, waiting files are sent the next time the drive is mounted. A file that was partly sent starts again from the beginning.
- **Works on several computers.** Log in with the same account and passphrase to see the same files.
- **Needs no server.** Golder talks directly to Telegram. There is no Golder account and no Golder cloud.

## Quick start

You need a Telegram account and a free API ID and API Hash from [my.telegram.org](https://my.telegram.org). The [setup guide](SETUP.md) shows how to get them.

**Windows 10 or 11**

1. Download **[Golder.exe](https://github.com/Gauravtiwari31/golder/releases/latest/download/Golder.exe)** and open it. There is nothing else to install.
2. If Windows shows "Windows protected your PC", select **More info**, then **Run anyway**. This appears because the file is not code-signed.
3. After logging in, select **Set up drive**. Golder installs two free tools, WinFsp and rclone, and Windows asks for your permission once.

**macOS 13 or newer** (Terminal):

```bash
curl -L https://github.com/Gauravtiwari31/golder/archive/refs/heads/main.tar.gz | tar xz
cd golder-main
bash install-mac.sh
```

**Android 10 or newer** (64-bit phone)

1. Download **[Golder.apk](https://github.com/Gauravtiwari31/golder/releases/latest/download/Golder.apk)** on your phone and open it.
2. Allow the installation when Android asks. The app is not from the Play Store, so Android shows a warning.

## Before you rely on it

- **Golder is not a backup.** Keep another copy of any file you cannot afford to lose.
- **Nobody can reset your passphrase.** If you lose it, your files cannot be recovered.
- **Wait for uploads to finish.** Your computer may say a copy is done before it has reached Telegram. Keep the original until the app's Uploads list shows nothing in progress or waiting.
- **Telegram sets the rules.** It can slow down heavy uploads, limit accounts or change its terms. Use an established account, not a brand new one.
- **Do not store files that change constantly,** such as databases or active project folders. Every save is a new upload.

Golder uses the Telegram API. It is an unofficial project and is not affiliated with Telegram. The [privacy policy](PRIVACY.md) lists what goes to Telegram and what stays on your device.

## How it works

```
Explorer / Finder
      │
   rclone               drive letter or folder, with a disk cache
      │
local WebDAV server     127.0.0.1 only, random address on every start
      │
   Golder               split into pieces, encrypt, retry
      │
private Telegram channel
```

The channel is an append-only log. A file exists only once its final "commit" record arrives, so a half-finished upload never appears as a file. The local SQLite index is only a cache: if you lose it, Golder rebuilds it from the channel. Renaming a file writes a new record and does not upload the data again.

In basic mode on Windows, Golder uses the WebDAV client built into Windows instead of rclone.

## Security and privacy

| Item | How it is protected |
|---|---|
| File contents, names and paths | AES-256-GCM, encrypted on your computer |
| Encryption key | Derived from your passphrase with scrypt |
| Remembered key | Windows DPAPI or the macOS Keychain |
| Telegram login and API Hash | Stored unencrypted in `.tgvault` in your home folder. **Never share this folder.** |
| Disk cache | **Not encrypted**, about 10 GB, deleted when you log out |

Telegram can still see the number and size of the encrypted pieces and when you upload them. On a Mac with several users, programs run by other users may be able to read the drive while it is mounted.

## Command line

Quit the app first, because only one program can use the Telegram session at a time. On Windows this needs the [source install](SETUP.md#install-from-source). Run these from the `golder` folder:

```powershell
.venv\Scripts\golder ls
.venv\Scripts\golder put report.pdf /docs/
.venv\Scripts\golder get /docs/report.pdf .
.venv\Scripts\golder verify --deep
```

On a Mac, use `~/.tgvault/env/bin/golder` instead.

## Contributing

Bug reports, Mac testing and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems privately, as described in [SECURITY.md](SECURITY.md).

## Development

```powershell
.venv\Scripts\python -m pytest -q -n 4                    # all tests, no Telegram account needed
.venv\Scripts\python tests\check_mount.py U               # a real drive with pretend storage
.venv\Scripts\python tests\check_full_mode.py resume U    # also: cold, outage, crash
.venv\Scripts\python tests\fake_app.py                    # the whole app with a pretend account
```

To build `Golder.exe` yourself, run `build-exe.ps1`. The macOS checks can be started by hand from the repository's Actions tab.

| File | Purpose |
|---|---|
| `crypto.py`, `vault.py`, `index.py`, `store.py` | Encryption, storage log, local index, Telegram access |
| `drive.py`, `dav.py` | Streaming uploads, partial reads, folders, WebDAV server |
| `mount.py`, `windows.py`, `winsec.py`, `mac.py`, `keeper.py` | Mounting and system integration |
| `session.py`, `app.py`, `shell.py`, `ui/` | Login, app logic, window |
| `cli.py` | Command line |

The Python package and data folder are called `tgvault`, the project's first name. They keep that name so existing vaults still open.

The Android app is in `android/` and runs the same engine, with `phone.py` in place of the drive. Build it with `gradle assembleRelease` (Gradle 9.9, JDK 25, Android SDK 36).

## Built with

[Telethon](https://docs.telethon.dev), [rclone](https://rclone.org), [WinFsp](https://winfsp.dev), [cryptography](https://cryptography.io), [aiohttp](https://docs.aiohttp.org) and [pywebview](https://pywebview.flowrl.com).
