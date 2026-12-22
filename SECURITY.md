# Security policy

Golder keeps people's private files, so security reports are welcome and taken seriously.

## Report a problem privately

**Do not open a public issue.** Use [Report a vulnerability](https://github.com/Gauravtiwari31/golder/security/advisories/new) on GitHub. Only the maintainer can see the report.

Include what an attacker could do, the steps to reproduce it and the Golder version. You will get an answer within 7 days. Please give us time to release a fix before you talk about the problem in public.

## What counts

- Reading or changing someone's files without their passphrase
- Getting the passphrase, vault key, Telegram login or API Hash
- Reaching the local server or the mounted drive from a web page, another user or another app
- Making Golder lose or damage files

Problems in Telegram, rclone, WinFsp or other tools Golder uses belong to those projects. Tell us anyway if Golder uses them in an unsafe way.

## Known limits

These are documented and are not vulnerabilities:

- Telegram sees the number and size of the encrypted pieces and when they are uploaded.
- The Telegram login in `~/.tgvault` is not encrypted. Anyone who can read your home folder can use your Telegram account.
- The disk cache used for large files is not encrypted.
- On a Mac with several users, other users' programs may read the drive while it is mounted.
- Telegram can limit or ban accounts.

## Supported versions

Only the latest release gets fixes.
