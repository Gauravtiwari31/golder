# Golder setup guide

1. [Get your Telegram API ID and API Hash](#1-get-your-telegram-api-id-and-api-hash)
2. Install Golder on [Windows](#2a-install-on-windows) or [macOS](#2b-install-on-macos)
3. [Log in and create your vault](#3-log-in-and-create-your-vault)
4. [Use the drive](#4-use-the-drive)
5. [Add another computer](#5-add-another-computer)
6. [Update](#6-update) or [uninstall](#7-uninstall)
7. [Fix a problem](#8-fix-a-problem)

## 1. Get your Telegram API ID and API Hash

These are free. They let Golder connect to your Telegram account.

1. Open [my.telegram.org](https://my.telegram.org) in your browser.
2. Enter your phone number with the country code, for example `+91…`.
3. Open the Telegram app on your phone. The login code arrives there as a message, not by SMS. Enter it on the website.
4. Select **API development tools**.
5. Fill in the form:

   | Field | What to enter |
   |---|---|
   | App title | Any name without the word "Telegram", such as `My Drive App` |
   | Short name | 5 to 32 letters and numbers, such as `mydriveapp1` |
   | URL | Leave empty |
   | Platform | Desktop |
   | Description | A short line, such as `Personal file drive` |

6. Select **Create application**.
7. Copy **App api_id** (a number) and **App api_hash** (32 letters and numbers).

If you already have an API ID, the page shows it instead of the form. Use that one.

**Keep the API Hash secret**, like a password.

## 2a. Install on Windows

You need Windows 10 or 11.

1. Download **[Golder.exe](https://github.com/Gauravtiwari31/golder/releases/latest/download/Golder.exe)**.
2. Move it to a folder where it can stay, such as `Documents`, and open it. The first start can take a little while.
3. If Windows shows "Windows protected your PC", select **More info**, then **Run anyway**. This appears because the file is not code-signed. Only download Golder from this repository.
4. Recommended: turn on large-file support. Without it, the drive only accepts files up to 50 MB. Open **PowerShell** from the Start menu and run these one at a time:

   ```powershell
   winget install WinFsp.WinFsp
   ```

   ```powershell
   winget install Rclone.Rclone
   ```

   Select **Yes** when Windows asks for permission. If the drive is already mounted, select **Unmount drive** and then **Mount drive** in Golder.

### Install from source

Use this instead of `Golder.exe` if you want the command line or want to change the code. You need [Git](https://git-scm.com) and Python 3.12 (`winget install Python.Python.3.12`).

```powershell
git clone https://github.com/Gauravtiwari31/golder.git
cd golder
powershell -ExecutionPolicy Bypass -File install.ps1
```

The installer adds a **Golder** shortcut to your Desktop and Start menu and opens the app. Keep the `golder` folder where it is, because the shortcuts use it. The script `setup-drive.ps1` turns on large-file support.

## 2b. Install on macOS

You need macOS 13 or newer. No admin password is needed. The macOS version is new, so please [report any problem](https://github.com/Gauravtiwari31/golder/issues).

1. Open **Terminal**: press Command + Space, type `Terminal` and press Return.
2. Paste these lines and press Return:

   ```bash
   cd ~/Downloads
   curl -L https://github.com/Gauravtiwari31/golder/archive/refs/heads/main.tar.gz | tar xz
   cd golder-main
   bash install-mac.sh
   ```

3. Wait a few minutes. The installer downloads Python, rclone and the packages into `~/.tgvault`, creates **Golder** in the Applications folder inside your home folder, and opens it.

You can delete the `golder-main` folder afterwards. Large files work without any extra step.

## 3. Log in and create your vault

1. **API keys.** Enter your API ID and API Hash, then select **Save and continue**.
2. **Log in.** Choose one way:
   - **QR code:** on your phone, open Telegram, then **Settings**, **Devices**, **Link Desktop Device**, and scan the code.
   - **Phone number:** enter your number with the country code, then the code that arrives in the Telegram app.

   If your account has a two-step password, Golder asks for it too.
3. **Passphrase.** Create a vault passphrase with at least 12 characters. Four or five random words work well.

   > **Save the passphrase in a password manager now.** It encrypts all your files. If you lose it, nobody can recover them.

4. **Drive.** Golder mounts the drive. Select **Open drive** to see it.

Golder creates a private channel in your Telegram account. Do not post in it or delete its messages.

## 4. Use the drive

**Test it first.** Copy one small file to the drive, wait for the upload to finish, then open it from the drive.

After that, use it like any other drive. A few things to know:

- **Wait for uploads.** Your computer may say a copy is finished while Golder is still sending the file. Look at **Uploads** in the app, and keep the original until nothing is in progress or waiting.
- **Leave free disk space.** Large files need about their own size in free space until they are uploaded.
- **Closing the window does not stop Golder.** It keeps running in the Windows system tray or the Mac menu bar. To stop it, select **Quit Golder**.
- **Quitting during an upload is safe, but a partly sent file starts again** from the beginning next time.
- **Start at login** is in the app's settings.

## 5. Add another computer

Install Golder there and enter the same API ID, API Hash, Telegram account and passphrase. Your files appear after the file list loads. Windows and Mac can share the same vault.

If both computers are running, select **Refresh** to see changes made on the other one.

## 6. Update

Wait for uploads to finish and quit Golder first.

**Windows:** download the new [Golder.exe](https://github.com/Gauravtiwari31/golder/releases/latest/download/Golder.exe) and replace the old file. If you installed from source, run `git pull` in the `golder` folder, then run `install.ps1` again.

**macOS:** repeat the steps in [Install on macOS](#2b-install-on-macos).

Your login, settings and files stay as they are.

## 7. Uninstall

This does not delete your files from Telegram.

1. Wait for uploads to finish.
2. In Golder, turn off **Start at login** and select **Log out**. Then select **Quit** from the Golder icon in the system tray or menu bar.
3. Delete the app:
   - **Windows:** `Golder.exe`, or the `golder` folder and its two shortcuts if you installed from source. You can also uninstall WinFsp and rclone in Windows Settings.
   - **macOS:** `Golder` in `~/Applications`.
4. Delete the `.tgvault` folder in your home folder.

To delete the stored files too, delete the Golder channel in Telegram. This cannot be undone.

## 8. Fix a problem

| Problem | What to do |
|---|---|
| my.telegram.org only shows "ERROR" | Open **API development tools** again, as the ID is sometimes created anyway. Otherwise try another short name. |
| The login code does not arrive | Look in the Telegram app, not in SMS. Check the country code, wait a little and try again. |
| Golder does not accept the API keys | The ID is only a number. The Hash is exactly 32 characters. Remove any spaces. |
| The QR code does not scan | Use **Link Desktop Device** inside Telegram, not the phone's normal camera. |
| A file fails with "too big for basic mode" (Windows) | Turn on large-file support (step 4 in [Install on Windows](#2a-install-on-windows)), then unmount and mount the drive. |
| The drive is missing | Open Golder and select **Mount drive**. On Windows, try another letter. |
| "The folder ~/Golder has files in it" (macOS) | Move those files somewhere else, then mount again. |
| "rclone is missing" (macOS) | Run `install-mac.sh` again. |
| Uploads are slow | Speed depends on your upload speed, and Telegram can slow down free accounts after heavy use. Golder retries by itself. |
| "Python 3.12 is missing" (Windows, source install) | Run `winget install Python.Python.3.12`, open a new PowerShell window and run the installer again. |
| PowerShell 7 reports "Null character in path" on the drive | This is a Windows bug in basic mode. Use Explorer, or turn on large-file support. |

**Still stuck?** [Open an issue](https://github.com/Gauravtiwari31/golder/issues) with your system version, what you did and the message you saw. Details are in `app.log` inside the `.tgvault` folder. The log can contain your file names, so remove anything private first. Never post your API Hash, login code, passphrase or any other file from that folder.
