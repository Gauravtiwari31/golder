"""Command line: `tgvault <command>` (or `python -m tgvault <command>`)."""
from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath

from .config import home_dir, load_config
from .crypto import WrongPassphrase, new_header, unlock
from .index import Index
from .store import TelegramStore, connect, open_channel
from .vault import Vault, VaultError, header_record, norm, read_header


def ask_passphrase(confirm: bool = False) -> str:
    if os.environ.get("TGVAULT_PASSPHRASE"):
        return os.environ["TGVAULT_PASSPHRASE"]
    pw = getpass.getpass("vault passphrase: ")
    if confirm:
        if len(pw) < 12:
            raise SystemExit("use at least 12 characters (4-5 random words is good)")
        if getpass.getpass("repeat: ") != pw:
            raise SystemExit("passphrases do not match")
    return pw


def human(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"


async def open_vault(home: Path, init: bool):
    cfg = load_config(home)
    index = Index(home / "index.db")
    client = await connect(cfg.api_id, cfg.api_hash, home)
    saved = index.get_meta("channel_id")
    chan, cid = await open_channel(client, cfg.vault_name, int(saved) if saved else None, create=init)
    index.set_meta("channel_id", str(cid))
    store = TelegramStore(client, chan)
    raw = index.get_meta("header")
    if raw is None and not init:
        raise SystemExit("run `tgvault init` first")
    header = json.loads(raw) if raw else await read_header(store)
    created = header is None
    if created:                                     # brand-new vault
        header, key = new_header(ask_passphrase(confirm=True))
        await store.put_text(header_record(header))
    else:                                           # existing vault (maybe on a new machine)
        key = unlock(ask_passphrase(), header)
    index.set_meta("header", json.dumps(header))
    return Vault(store, index, key, cfg.chunk_size, cfg.workers), client, created, cfg


async def run(args) -> None:
    vault, client, created, cfg = await open_vault(home_dir(), init=args.cmd == "init")
    try:
        await dispatch(vault, cfg, created, args)
    finally:
        vault.index.close()
        await client.disconnect()


async def dispatch(v: Vault, cfg, created: bool, a) -> None:
    if a.cmd == "init":
        if created:
            print("vault created. Lose the passphrase = lose the data.")
        else:
            problems = await v.rebuild()
            print(f"vault attached, {len(v.ls())} files")
            for p in problems:
                print("  !", p)

    elif a.cmd == "put":
        src = Path(a.local)
        if src.is_dir():
            if not a.recursive:
                raise SystemExit(f"{src} is a folder: use -r")
            base = norm(a.remote or src.name)
            for p in sorted(x for x in src.rglob("*") if x.is_file()):
                remote = norm(f"{base}/{p.relative_to(src).as_posix()}")
                if v.index.latest(remote) and not a.force:
                    print("skip (already uploaded)", remote)
                    continue
                await v.put(p, remote, force=a.force, restart=a.restart)
        else:
            remote = a.remote or "/"
            if remote.endswith(("/", "\\")):
                remote += src.name
            await v.put(src, remote, force=a.force, restart=a.restart)

    elif a.cmd == "get":
        remote = norm(a.remote)
        if a.recursive:
            pfx = "/" if remote == "/" else remote + "/"
            base = Path(a.dest or ".")
            for r in v.ls(pfx):
                out = base.joinpath(*r["path"][len(pfx):].split("/"))
                if out.exists() and not a.force:
                    print("skip (exists)", out)
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                await v.get(r["path"], out, force=a.force)
        else:
            dest = Path(a.dest) if a.dest else Path(PurePosixPath(remote).name)
            if dest.is_dir():
                dest = dest / PurePosixPath(remote).name
            await v.get(remote, dest, force=a.force)

    elif a.cmd == "ls":
        rows = v.ls(norm(a.prefix) if a.prefix else "/")
        for r in rows:
            print(f"{human(r['size']):>10}  {datetime.fromtimestamp(r['ts']):%Y-%m-%d %H:%M}  {r['path']}")
        print(f"{len(rows)} files, {human(sum(r['size'] for r in rows))}")

    elif a.cmd == "rm":
        print(f"deleted {await v.rm(a.remote)} file(s)")

    elif a.cmd == "verify":
        problems = await v.verify(norm(a.prefix) if a.prefix else "/", deep=a.deep)
        for p in problems:
            print("  !", p)
        print("OK" if not problems else f"{len(problems)} problem(s)")
        if problems:
            raise SystemExit(1)

    elif a.cmd == "rebuild":
        problems = await v.rebuild()
        for p in problems:
            print("  !", p)
        print(f"index rebuilt: {len(v.ls())} files")

    elif a.cmd == "gc":
        junk = await v.gc(timedelta(hours=cfg.gc_grace_hours), delete=a.yes)
        verb = "deleted" if a.yes else "would delete"
        hint = " (run again with --yes)" if junk and not a.yes else ""
        print(f"{verb} {len(junk)} message(s){hint}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="tgvault", description="Encrypted file storage on your Telegram account")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="log in, create (or attach to) the vault channel")

    s = sub.add_parser("put", help="upload a file or folder")
    s.add_argument("local")
    s.add_argument("remote", nargs="?")
    s.add_argument("-r", "--recursive", action="store_true")
    s.add_argument("--force", action="store_true", help="replace an existing remote file")
    s.add_argument("--restart", action="store_true", help="throw away a partial upload")

    s = sub.add_parser("get", help="download a file or folder")
    s.add_argument("remote")
    s.add_argument("dest", nargs="?")
    s.add_argument("-r", "--recursive", action="store_true")
    s.add_argument("--force", action="store_true", help="overwrite local files")

    s = sub.add_parser("ls", help="list files")
    s.add_argument("prefix", nargs="?")

    s = sub.add_parser("rm", help="delete a remote file")
    s.add_argument("remote")

    s = sub.add_parser("verify", help="check that files are intact")
    s.add_argument("prefix", nargs="?")
    s.add_argument("--deep", action="store_true", help="download + decrypt + hash everything")

    sub.add_parser("rebuild", help="rebuild the local index from the channel")

    s = sub.add_parser("gc", help="find (and with --yes delete) leftover messages")
    s.add_argument("--yes", action="store_true")

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("telethon.client.users").setLevel(logging.INFO)   # shows flood-wait sleeps
    try:
        asyncio.run(run(args))
    except (VaultError, WrongPassphrase) as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        sys.exit("\ninterrupted: run the same command again to resume")
