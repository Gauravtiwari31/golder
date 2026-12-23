# Contributing to Golder

Thanks for helping. Golder keeps people's files, so the bar is simple: **a change must never lose data or lock someone out of their vault.** This guide shows how to set up, test and send a change.

You do not need a Telegram account to work on Golder. Every test uses a pretend account.

## Ways to help

- **Report a bug.** Use the [bug report form](https://github.com/Gauravtiwari31/golder/issues/new?template=bug.yml).
- **Test on a Mac.** The macOS version has not been confirmed on a real Mac yet. Run `tests/check_mac_app.py` and tell us what happens.
- **Improve the docs.** If a step in [SETUP.md](SETUP.md) confused you, it will confuse others too.
- **Fix an issue.** Look for the [`good first issue`](https://github.com/Gauravtiwari31/golder/labels/good%20first%20issue) label.
- **Suggest a feature.** Open a [feature request](https://github.com/Gauravtiwari31/golder/issues/new?template=feature.yml) before you build something big, so we can agree on the approach first.

**Security problems go to [SECURITY.md](SECURITY.md), not to public issues.**

## Set up

You need Python 3.12 and Git.

**Windows (PowerShell):**

```powershell
git clone https://github.com/Gauravtiwari31/golder.git
cd golder
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[fast,app,dev]"
```

**macOS or Linux:**

```bash
git clone https://github.com/Gauravtiwari31/golder.git
cd golder
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[fast,app,dev]"
```

If you have [uv](https://docs.astral.sh/uv/), `uv venv --python 3.12` also works.

## Run it

| Command | What it does |
|---|---|
| `python -m pytest -q -n 4` | All tests. Needs no Telegram account and takes about 15 seconds |
| `python tests/fake_app.py` | The whole app with a pretend account. Open the printed address in a browser. API ID `1234567`, API Hash 32 × `a`, phone `+910000000000`, code `12345`, two-step password `two-step` |
| `python tests/check_mount.py [letter]` | Mounts a real drive with pretend storage and uses it like Explorer or Finder would |
| `python tests/check_full_mode.py <cold\|resume\|outage\|crash\|finder> [letter]` | Large-file mode: cache loss, quitting mid-upload, Telegram outage, app crash |
| `python tests/check_mac_app.py` | macOS only: window, menu bar icon and quitting |
| `python -m tgvault.shell` | The real app with your own Telegram account |

Use `.venv\Scripts\python` on Windows or `.venv/bin/python` elsewhere. The `check_*` scripts mount a real drive, so close them with Ctrl+C rather than killing the window.

To use your real account while developing, set `TGVAULT_HOME` to an empty folder first. Otherwise you share the login and vault of your installed app, and only one program can use a Telegram session at a time.

## How the code fits together

```
Explorer / Finder ── rclone or the system's WebDAV client
                          │
                     dav.py         WebDAV server on 127.0.0.1, random token
                          │
                     drive.py       streaming writes, partial reads, folders, rename
                          │
                     vault.py       encrypted chunks, commit records, rebuild, gc
                          │
                     store.py       Telegram through Telethon, with retries
```

| Area | Files |
|---|---|
| Storage engine | `crypto.py`, `vault.py`, `index.py`, `store.py`, `config.py`, `cli.py` |
| The drive | `drive.py`, `dav.py`, `mount.py` |
| One file per system | `windows.py` + `winsec.py` + `fullmode.py`, `mac.py` + `keeper.py`, `android.py` |
| The app | `session.py` (login), `app.py` (stages and local API), `shell.py` (window and tray), `phone.py` (Android), `ui/` |
| Android | `android/`: a Java shell around the same Python code, built with [Chaquopy](https://chaquo.com/chaquopy/) |

`system.py` picks the right per-system module. Code outside those modules must not import Windows-only or macOS-only libraries.

## Rules that protect people's data

Read these before you change anything in the storage engine.

1. **Never change the stored format.** Record names (`tgv1:header`, `tgv1:c`, `tgv1:commit`, `tgv1:tomb`), the AAD strings, the key check, the folder marker `.tgvault-folder` and the meaning of the commit fields must stay as they are. Changing any of them makes existing vaults unreadable. A new format needs a new prefix and code that still reads `tgv1`.
2. **Keep the old names.** The data folder `~/.tgvault`, the package name `tgvault`, the channel name `tgvault` and the rclone remote `[tgvault]` (its name is the cache folder's name) stay, even though the app is called Golder.
3. **A file exists only after its commit record.** Upload all chunks first, then write the commit. Delete in this order: tombstone, then messages, then the index.
4. **Never replace or delete before the replacement is safe.** The old copy goes only after the new commit succeeded.
5. **The index is only a cache.** Anything that matters must be recoverable from the channel with `rebuild`.
6. **No secrets in logs, URLs or the command line.** Passphrases, keys, the API Hash and the local tokens never appear there.
7. **Only use library cryptography.** No home-made encryption.

## Tests

- Every bug fix comes with a test that fails without the fix.
- Tests must not need a network, a Telegram account or a real drive. Use `MemoryStore` and `FakeClient` from `tests/fakes.py`, or `Account` and `session_for` from `tests/fake_app.py`.
- When a change touches mounting, also run the matching `check_*` script on your system and say in the pull request which one you ran.
- Tests run on Windows and Linux for every pull request. The macOS checks run by hand from the Actions tab.

To check that a new test really guards something, break the code on purpose and make sure the test fails.

## Code style

- Python 3.11 or newer, with type hints where they help.
- Small functions, plain names, and comments that explain *why*, not what.
- Messages shown to people are short, plain English, and say what to do next. Give the exact button or menu name.
- No new dependency without a good reason. Pin its version in `pyproject.toml`, and check that it has wheels for Windows, both kinds of Mac and, if the phone needs it, Android.
- The app's page has a strict Content-Security-Policy: no inline scripts or styles and nothing loaded from the internet.

## Send a pull request

1. Fork the repository and create a branch from `main`.
2. Make one focused change. Unrelated fixes go in separate pull requests.
3. Run `python -m pytest -q -n 4`.
4. Update `README.md` or `SETUP.md` if people will see the change.
5. Open the pull request and fill in the template.

Write commit messages in the imperative, such as "Show storage used on the phone". Never commit `.tgvault` files, `*.session`, `config.toml`, signing keys or built `.exe`/`.apk` files.

## Android

You need JDK 17 or newer, Gradle 9.9, the Android SDK (platform 36) and Python 3.13. If Gradle does not find Python, set `GOLDER_PYTHON` to its full path. Point `android/local.properties` at the SDK (`sdk.dir=...`), then run in `android/`:

```bash
gradle assembleDebug -Pemulator
```

The debug build uses the pretend Telegram account, so you can try it in an emulator. Install it with `adb install app/build/outputs/apk/debug/app-debug.apk`. Always check a built APK with `python check_apk.py <apk>`.

Release builds need the signing key, which only the maintainer has.

## Releases (maintainer)

1. Raise the version in `pyproject.toml`, `tgvault/session.py`, `install-mac.sh` and `android/app/build.gradle` (`versionName`, and `versionCode` +1).
2. Run the tests and the `check_*` scripts.
3. Build `dist\Golder.exe` with `build-exe.ps1` and the APK with `gradle clean assembleRelease` and the Google Play bundle with `gradle -Pplay bundleRelease`, then run `android/check_apk.py` on both.
4. Test the exact files you will upload.
5. Attach the `.exe` and the APK to one GitHub release, so the `releases/latest/download/...` links keep working.

## Be kind

Be patient and respectful with everyone. Harassment and personal attacks are not accepted. If someone makes you uncomfortable, contact the maintainer through GitHub.
