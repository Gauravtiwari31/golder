# Golder privacy policy

Last updated: 23 December 2026

This policy covers the Golder apps for Android, Windows and macOS, published by Gauravtiwari31. Golder stores your files, encrypted, in your own Telegram account.

**In short:** Golder has no servers, no ads and no analytics. The developer receives no data from the app and cannot see your files, your phone number or your Telegram account.

## What Golder sends to Telegram

Golder uses the Telegram API. When you connect your account, the app talks directly to Telegram's servers over an encrypted connection. Telegram receives:

- **Your login:** your phone number and login code if you log in with a number, and proof of your two-step password if you have one. The API ID and API Hash you entered are used for every connection.
- **Your encrypted files:** each file is split into pieces and encrypted on your device with AES-256-GCM before it is sent. File names and folder names are encrypted too. The pieces are stored in a private channel in your own account.
- **Technical details:** your IP address, the app's name and version and your system's version, as with any Telegram app.

To find your vault on a new device, Golder looks through the names of your chats for its own channel. This happens on your device. Golder does not read your messages or contacts.

Telegram cannot read the contents or names of your files, because the key comes from your vault passphrase and never leaves your device. It can see how many pieces there are, how big they are and when you upload them.

Telegram handles this data under its own [privacy policy](https://telegram.org/privacy). Golder is an unofficial app and is not made by Telegram.

## What stays on your device

- The API ID and API Hash, the Telegram login, your settings and a list of your files, so that Golder works after a restart
- The vault key, if you choose to remember it. It is locked with the Android Keystore, Windows DPAPI or the macOS Keychain
- On a computer, temporary decrypted copies of files you open and of files that wait to be uploaded
- On Android:
  - Small pictures of your photos and pieces of files you looked at, both encrypted, so that they open faster the next time. You can delete them under **Settings**, **Temporary files**
  - Decrypted copies of files that you open in another app or share. Golder deletes old ones by itself
  - Your favourites, the files you opened last, how far you watched a video, and the list of files that still have to be uploaded or saved
- A log of errors, which can contain file names. It is only shared if you send it to someone yourself

On Android, all of this is in the app's private storage and is left out of Android's backups. On a computer it is in the `.tgvault` folder in your home folder.

## Permissions on Android

- **Internet:** to reach Telegram.
- **Network state:** to see whether the phone is online and on Wi-Fi, for the setting **Only on Wi-Fi**.
- **Notifications, foreground service and wake lock:** to finish uploads and downloads you started, and to show their progress.
- **Biometrics:** for the app lock, if you turn it on. Android checks your fingerprint, face or PIN and only tells Golder whether it was right. Golder never sees them.

Golder does not ask for access to your photos, contacts, location, camera or microphone. It only reads the files you choose or share with it.

## The demo on Android

The demo works without a Telegram account. Its files stay on your phone and are deleted when you leave the demo. Nothing is sent to Telegram.

## Other services

On Windows, Golder downloads two free tools, WinFsp and rclone, if you select **Set up drive**. On a Mac, the installer downloads the parts it needs. The sites they come from see your IP address. The Android app contacts only Telegram. The version from GitHub also has a small game in it, which is loaded from play.notwork.world when you start it. That site then sees your IP address. It gets nothing about your account or your files.

## Delete your data

- **From your device:** select **Log out** in Golder. This ends the Telegram login and removes the file list, the remembered key, temporary copies and everything the app remembers about your files, except the log of errors. The API ID and API Hash stay for the next login. Uninstalling the Android app removes everything it stored. On a computer, delete the `.tgvault` folder.
- **From Telegram:** delete the files in Golder, or delete the Golder channel in Telegram. This cannot be undone.

There is no Golder account, so there is nothing for the developer to delete.

## Children

Golder is not made for children.

## Changes and questions

Changes to this policy appear on this page with a new date. For questions, use the developer contact on Golder's Google Play page or [open an issue](https://github.com/Gauravtiwari31/golder/issues). Issues are public, so please do not write anything private there.
