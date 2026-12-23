"""The phone's file list: folders, search, types, moving, favourites, storage. A part of PhoneApp (phone.py)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import PurePosixPath

from .app import Refused
from .drive import DIR_MARK, parent
from .vault import VaultError, norm

log = logging.getLogger("tgvault")
FOUND_MAX = 2000        # more search results than this help nobody
RECENT_MAX = 100
QUICK = 1.5             # seconds a move or delete may keep the page waiting before it goes on in the background

DOING = {"move": "Moving", "delete": "Deleting", "rename": "Renaming"}

KINDS = {
    "photo": "jpg jpeg jfif png gif webp bmp heic heif avif tif tiff svg dng cr2 cr3 nef arw raf orf rw2",
    "video": "mp4 m4v mkv mov avi webm 3gp 3g2 mpg mpeg wmv flv mts m2ts ogv",
    "audio": "mp3 m4a aac flac wav ogg oga opus wma amr mid midi aif aiff",
    "document": "pdf doc docx docm dot dotx odt rtf txt md log xls xlsx xlsm xlsb ods csv tsv ppt pptx pps ppsx odp "
                "epub mobi azw3 djvu htm html xml json pages numbers key",
    "archive": "zip rar 7z tar gz tgz bz2 xz zst iso",
}
KIND_OF = {ext: kind for kind, exts in KINDS.items() for ext in exts.split()}


def kind_of(name: str) -> str:
    stem, _, ext = name.rpartition(".")
    return KIND_OF.get(ext.lower(), "other") if stem else "other"


def plain(text: str) -> str:
    """For comparing names: a Mac may write the same letter in another way than a phone."""
    return unicodedata.normalize("NFC", text).casefold()


class Tree:
    """All files at one moment. Built once after each change, so that opening a folder does not read the index again."""

    def __init__(self, rows):
        self.files: list[dict] = []
        self.folders: dict[str, dict] = {}
        self.kids: dict[str, list[dict]] = {}
        self.sums: dict[str, str] = {}              # id -> checksum of the content
        self.by_id: dict[str, dict] = {}
        self.folder("/")
        newest = {row[1]: row for row in rows}      # rows come oldest first: the newest copy of a path wins
        for fid, path, size, mtime, checksum in newest.values():
            up, _, name = path.rpartition("/")
            up = up or "/"
            box = self.folder(up)
            if name == DIR_MARK:
                continue
            e = {"name": name, "path": path, "dir": False, "size": size, "time": mtime, "id": fid, "kind": kind_of(name)}
            self.kids[up].append(e)
            self.files.append(e)
            self.by_id[fid], self.sums[fid] = e, checksum
            while True:                             # a folder counts everything below it
                box["count"] += 1
                box["size"] += size
                box["time"] = max(box["time"], mtime)
                if up == "/":
                    break
                up = up.rpartition("/")[0] or "/"
                box = self.folders[up]
        self.names = [(plain(e["name"]), e) for e in (*self.folders.values(), *self.files) if e["path"] != "/"]

    def folder(self, path: str) -> dict:
        if path not in self.folders:
            up, _, name = path.rpartition("/")
            e = {"name": name, "path": path, "dir": True, "size": 0, "time": 0, "id": "", "kind": "folder", "count": 0}
            if path != "/":
                self.folder(up or "/")
                self.kids[up or "/"].append(e)
            self.folders[path], self.kids[path] = e, []
        return self.folders[path]


@dataclass
class Work:
    """One move or delete, for the progress line."""
    verb: str                   # see DOING
    total: int                  # files
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    done: int = 0
    now: str = ""               # the folder that is being emptied, and how many files it had
    size: int = 0
    failed: list = field(default_factory=list)
    error: str = ""
    stop: bool = False
    finished: bool = False


class Files:
    work: Work | None = None
    work_task: asyncio.Task | None = None
    step: asyncio.Task | None = None        # the folder that is being moved or deleted now
    again: asyncio.Task | None = None       # see read_again()

    async def files_logout(self) -> None:
        """Forget everything kept about this account's files."""
        for task in (self.work_task, self.step, self.again):
            if task:
                task.cancel()
        self.work = self.work_task = self.step = self.again = None
        self.seen_tree = "", None
        self.marks_of = None
        (self.home / "marks.json").unlink(missing_ok=True)

    def files_state(self) -> dict:
        return {"rev": self.rev, "work": self.work_state()}

    @property
    def rev(self) -> str:
        """Changes whenever a file does."""
        row = self.index.db.execute("SELECT COUNT(*), MAX(commit_msg) FROM files").fetchone()
        return f"{row[0]}-{row[1]}-{len(self.vault.blanks)}"

    # ---------------------------------------------------------------- lists
    seen_tree: tuple[str, Tree | None] = "", None

    async def tree(self) -> Tree:
        rev, tree = self.seen_tree
        if tree is None or rev != self.rev:
            rev = self.rev
            rows = self.index.db.execute("SELECT fid, path, size, mtime, sha256 FROM files WHERE status = 'complete'"
                                         " ORDER BY commit_msg").fetchall()
            tree = await asyncio.to_thread(Tree, rows)
            self.seen_tree = rev, tree
        return tree

    def with_marks(self, entries) -> list[dict]:
        fav = self.marks["fav"]
        return [e | {"fav": True} if e["id"] in fav else e for e in entries]

    async def on_list(self, path: str) -> dict:
        self.need("ready")
        tree, path = await self.tree(), norm(path)
        while path not in tree.folders:                 # deleted on another device: show what is left
            path = parent(path)
        items = sorted(tree.kids[path], key=lambda e: (not e["dir"], e["name"].casefold()))
        return {"path": path, "items": self.with_marks(items)}

    async def on_search(self, text: str, kind: str = "all") -> dict:
        """Every word has to be in the name."""
        self.need("ready")
        words = plain(text).split()
        found = [e for name, e in (await self.tree()).names
                 if kind in ("all", e["kind"]) and all(w in name for w in words)]
        found.sort(key=lambda e: (not e["dir"], e["name"].casefold()))
        return {"items": self.with_marks(found[:FOUND_MAX]), "total": len(found)}

    async def on_everywhere(self, kinds: list) -> dict:
        """All files of some types, whatever folder they are in. No types: all files."""
        self.need("ready")
        return {"items": self.with_marks(e for e in (await self.tree()).files if not kinds or e["kind"] in kinds)}

    async def on_folders(self, path: str) -> dict:
        self.need("ready")
        tree, path = await self.tree(), norm(path)
        while path not in tree.folders:
            path = parent(path)
        return {"path": path, "items": [e for e in tree.kids[path] if e["dir"]]}

    async def on_space(self) -> dict:
        """What needs the room: by type, the largest files and files with the same content."""
        self.need("ready")
        tree = await self.tree()

        def count():
            kinds = {k: [0, 0] for k in (*KINDS, "other")}
            same: dict[tuple, list] = {}
            for e in tree.files:
                kinds[e["kind"]][0] += 1
                kinds[e["kind"]][1] += e["size"]
                if e["size"] and tree.sums[e["id"]]:
                    same.setdefault((tree.sums[e["id"]], e["size"]), []).append(e)
            groups = sorted((sorted(g, key=lambda e: e["time"]) for g in same.values() if len(g) > 1),
                            key=lambda g: -g[0]["size"] * (len(g) - 1))
            return {"kinds": kinds, "largest": sorted(tree.files, key=lambda e: -e["size"])[:10], "same": groups[:500],
                    "extra": sum(g[0]["size"] * (len(g) - 1) for g in groups), "groups": len(groups)}
        found = await asyncio.to_thread(count)
        return found | {"largest": self.with_marks(found["largest"]), "same": [self.with_marks(g) for g in found["same"]]}

    # ---------------------------------------------------------------- favourites and recent files
    # Kept on this phone only, by file id: that stays the same after a rename or move.
    marks_of: tuple | None = None

    @property
    def marks(self) -> dict:
        if self.marks_of is None or self.marks_of[0] != self.home:      # the demo has its own folder
            try:
                saved = json.loads((self.home / "marks.json").read_text())
                saved = {"fav": dict(saved["fav"]), "recent": dict(saved["recent"])}
            except (OSError, ValueError, TypeError, KeyError):
                saved = {"fav": {}, "recent": {}}
            self.marks_of = self.home, saved
        return self.marks_of[1]

    def save_marks(self) -> None:
        part = self.home / "marks.part"
        part.write_text(json.dumps(self.marks))
        os.replace(part, self.home / "marks.json")

    async def on_favourite(self, ids: list, on: bool) -> None:
        self.need("ready")
        for i in ids:
            self.marks["fav"].pop(i, None)
            if on and i in (await self.tree()).by_id:
                self.marks["fav"][i] = int(time.time())
        self.save_marks()

    async def on_opened(self, id: str) -> None:
        self.need("ready")
        recent = self.marks["recent"]
        recent.pop(id, None)
        recent[id] = int(time.time())
        for old in list(recent)[:-RECENT_MAX]:
            del recent[old]
        self.save_marks()

    async def on_forget_recent(self) -> None:
        self.need("ready")
        self.marks["recent"].clear()
        self.save_marks()

    async def on_marked(self, which: str) -> dict:
        """Newest first. Files that were deleted meanwhile are left out."""
        self.need("ready")
        if which not in ("fav", "recent"):
            raise Refused("Unknown list.")
        by_id = (await self.tree()).by_id
        return {"items": self.with_marks(by_id[i] for i in reversed(self.marks[which]) if i in by_id)}

    # ---------------------------------------------------------------- names
    # vault.rename() and vault.write() replace a file that has the same name. So every new name is checked here
    # first, and names that are only about to exist count too. Check and reserve without an await in between.
    @cached_property
    def moving(self) -> dict[str, str]:
        """from -> to, while Telegram has not confirmed it."""
        return {}

    def taken(self, path: str) -> bool:
        """Is there a file or folder with this path, or will there be one in a moment?"""
        path = norm(path)
        if self.vault.stat(path) or any(t.path == path and t.state == "uploading" for t in self.vault.transfers):
            return True
        return any(path == to or path.startswith(to + "/") and self.vault.stat(src + path[len(to):])
                   for src, to in self.moving.items())

    def spare(self, folder: str, name: str) -> str:
        """photo.jpg, photo (1).jpg, ..."""
        p, n = PurePosixPath(name), 0
        while self.taken(path := norm(f"{folder}/{name}")):
            n += 1
            name = f"{p.stem} ({n}){p.suffix}"
        return path

    @staticmethod
    def good_name(name: str) -> str:
        name = name.strip()
        if not name or name in (".", "..") or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or name.endswith("."):
            raise Refused('A name cannot be empty, end with a dot or contain \\ / : * ? " < > |')    # Windows would fail
        return name

    def uploading_to(self, folder: str) -> bool:
        return any(t.path.startswith(folder + "/") and t.state == "uploading" for t in self.vault.transfers)

    def quiet_folder(self, path: str) -> None:
        if self.uploading_to(path):
            raise Refused(f"A file is being uploaded to {PurePosixPath(path).name}. Try again when it is done.")

    async def on_mkdir(self, path: str, name: str) -> dict:
        self.need("ready")
        target = norm(f"{path}/{self.good_name(name)}")
        if self.taken(target):
            raise Refused(f"{name.strip()} already exists here.")
        self.moving[target] = target                    # the name is taken from now on
        try:
            await self.vault.mkdir(target)
        finally:
            del self.moving[target]
        return {"path": target}

    async def on_rename(self, path: str, name: str) -> None:
        self.need("ready")
        path = norm(path)
        target = norm(f"{parent(path)}/{self.good_name(name)}")
        node = self.vault.stat(path)
        if node is None or path == "/":
            raise Refused("This is no longer there. It may have been renamed or deleted on another device.")
        if target == path:
            return
        if self.taken(target):
            raise Refused(f"{name.strip()} already exists here.")

        async def go(src: str) -> None:
            if self.taken(target):
                raise Refused(f"{name.strip()} already exists here.")
            await self.rename_now(src, target)
        await self.start_work("rename", [{"path": path, "id": node.fid}], go)

    async def rename_now(self, src: str, to: str) -> None:
        """The caller has just seen that `to` is free. Without an await in between nobody else can take it."""
        folder = self.is_folder(src)
        self.moving[src] = to
        try:
            await self.vault.rename(src, to)
        finally:
            del self.moving[src]
        if folder:
            self.folder_moved(src, to)                  # uploads that wait for it go to the new place

    # ---------------------------------------------------------------- moving and deleting several
    def where(self, item: dict) -> str | None:
        """The path an item has now. A file is found by its id, so another file that took its name is never touched."""
        if item.get("id"):
            row = self.index.db.execute("SELECT path FROM files WHERE fid = ? AND status = 'complete'", (item["id"],)).fetchone()
            path = row[0] if row else None
            return path if path and self.index.latest(path)["fid"] == item["id"] else None
        node = self.vault.stat(item["path"])
        return node.path if node and node.is_dir and node.path != "/" else None

    def outermost(self, items: list) -> list[dict]:
        """What is still there, without what is inside a folder that is chosen too."""
        found = {path: {"path": path, "id": i.get("id", "")} for i in items if (path := self.where(i))}
        if not found:
            raise Refused("These files are no longer there. They may have been moved or deleted on another device.")
        folders = tuple(p + "/" for p, i in found.items() if not i["id"])
        return [i for p, i in found.items() if not p.startswith(folders)]

    async def on_move(self, items: list, to: str, clash: str = "ask") -> dict | None:
        """clash: what to do with names that exist in the new folder: ask | both | skip | merge. Nothing is ever
        replaced: files get a number in their name, and so do folders, unless they are merged."""
        self.need("ready")
        self.no_work()
        to = norm(to)
        node = self.vault.stat(to)
        if node is None or not node.is_dir:
            raise Refused("That folder is no longer there.")
        todo = [i for i in self.outermost(items) if parent(i["path"]) != to]
        if not todo:
            return {"already": True}
        names, clashes = set(), []
        for i in todo:
            if not i["id"] and (to + "/").startswith(i["path"] + "/"):
                raise Refused("A folder cannot be moved into itself.")
            name = PurePosixPath(i["path"]).name
            if name in names or self.taken(f"{to}/{name}"):
                clashes.append(i)
            names.add(name)
        if clashes and clash == "ask":
            return {"clashes": [PurePosixPath(i["path"]).name for i in clashes], "count": len(todo),
                    "folders": sum(not i["id"] and self.is_folder(f"{to}/{PurePosixPath(i['path']).name}") for i in clashes)}
        if clashes and clash == "skip":
            todo = [i for i in todo if i not in clashes]

        async def go(src: str) -> None:
            name = PurePosixPath(src).name
            if clash == "merge" and self.is_folder(src) and self.is_folder(f"{to}/{name}"):
                await self.merge(src, norm(f"{to}/{name}"))
            else:
                await self.rename_now(src, self.spare(to, name))
        return await self.start_work("move", todo, go) if todo else {"already": True}

    def is_folder(self, path: str) -> bool:
        node = self.vault.stat(path)
        return node is not None and node.is_dir

    async def merge(self, src: str, to: str) -> None:
        """Moves what is in one folder into another one that has the same name, also after a move that broke off."""
        for n in self.vault.children(src):
            if n.is_dir and self.is_folder(f"{to}/{n.name}"):
                await self.merge(n.path, f"{to}/{n.name}")
            elif self.vault.stat(n.path):               # it can be gone by now
                await self.rename_now(n.path, self.spare(to, n.name))
                await asyncio.sleep(0.01)               # every step reads the index several times: let the page in
        if not self.vault.children(src) and not self.uploading_to(src):         # only its folder marker is left
            await self.vault.remove(src)
            self.folder_moved(src, to)

    async def on_remove(self, path: str) -> dict | None:
        self.need("ready")
        node = self.vault.stat(path)
        if node is None:
            raise Refused("This is no longer there. It may have been deleted on another device.")
        return await self.on_remove_many([{"path": node.path, "id": node.fid}])

    async def on_remove_many(self, items: list) -> dict | None:
        self.need("ready")
        self.no_work()

        async def go(path: str) -> None:
            node = self.vault.stat(path)
            if not node.is_dir and self.index.list(path + "/"):         # vault.remove() would take both
                raise Refused("A folder has the same name as this file. Rename the file first.")
            if node.is_dir:
                self.quiet_folder(path)                 # an upload can have started since the question
            await self.vault.remove(path)
        return await self.start_work("delete", self.outermost(items), go)

    # Telegram gets one or two messages per file, so this can take minutes. It goes on while the app is used.
    def count_below(self, folder: str) -> int:
        return self.index.db.execute("SELECT COUNT(*) FROM files WHERE status = 'complete' AND substr(path, 1, ?) = ?",
                                     (len(folder) + 1, folder + "/")).fetchone()[0]

    def no_work(self) -> None:
        if self.files_busy():
            raise Refused(f"{self.files_busy()}. Wait until this is done.")

    async def start_work(self, verb: str, items: list[dict], go) -> dict | None:
        self.no_work()
        for i in items:
            if not i["id"]:
                self.quiet_folder(i["path"])
        sizes = [1 if i["id"] else max(1, self.count_below(i["path"])) for i in items]
        work = self.work = Work(verb, sum(sizes))
        self.work_task = asyncio.create_task(self.do_work(work, items, sizes, go))
        await asyncio.wait([self.work_task], timeout=QUICK)
        if work.finished and work.failed and len(items) == 1:
            self.work = None                            # the page shows this answer instead
            raise Refused(work.error)
        return {"work": work.id}

    async def do_work(self, work: Work, items: list[dict], sizes: list[int], go) -> None:
        try:
            for item, size in zip(items, sizes):
                if work.stop:
                    break
                done = size
                try:
                    if path := self.where(item):
                        if not item["id"]:
                            work.now, work.size = path, size
                        self.step = asyncio.create_task(go(path))
                        await self.step
                except (Exception, asyncio.CancelledError) as e:
                    stopped = isinstance(e, asyncio.CancelledError)
                    if stopped and not work.stop:
                        raise                           # the app closes
                    done = max(0, size - self.count_below(work.now)) if work.now else 0
                    if not stopped:
                        self.explain(work, e, item["path"], done, size)
                    if stopped or not isinstance(e, Refused):
                        self.again = asyncio.create_task(self.read_again())
                    if stopped or isinstance(e, ConnectionError):
                        break                           # the others would fail too
                finally:
                    work.now, self.step = "", None
                    work.done += done
        finally:
            work.finished = True

    @staticmethod
    def explain(work: Work, e: Exception, path: str, done: int, size: int) -> None:
        name = PurePosixPath(path).name
        log.warning("%s failed: %r", work.verb, e)
        work.failed.append(name)
        work.error = str(e) if isinstance(e, (Refused, VaultError)) else \
            "No connection to Telegram. Try again when you are online." if isinstance(e, ConnectionError) else \
            f"Something went wrong ({type(e).__name__})."
        if done:
            work.error += f" {done} of {size} files were done, the rest is still in {name}."

    async def read_again(self) -> None:
        """When a change broke off, Telegram may have the last few messages although the index does not."""
        while self.vault and not self.tg.online:
            await asyncio.sleep(2)
        if self.vault:
            await self.on_refresh()

    async def on_stop_work(self) -> None:
        """Files that are already moved stay moved. A folder can end up in two parts, and moving it again joins them."""
        if self.work and not self.work.finished:
            self.work.stop = True
            if self.step and self.work.now:             # a single file is done in a moment anyway
                self.step.cancel()

    def work_state(self) -> dict | None:
        w = self.work
        if w is None:
            return None
        done = w.done + (max(0, w.size - self.count_below(w.now)) if w.now else 0)
        return {"id": w.id, "verb": w.verb, "total": w.total, "done": done, "finished": w.finished,
                "stopped": w.stop, "failed": len(w.failed), "error": w.error}

    def files_busy(self) -> str:
        """What is being moved or deleted now, for the notification. Empty: nothing."""
        if self.work is None or self.work.finished or self.vault is None:
            return ""
        s = self.work_state()
        return f"{DOING[s['verb']]} {s['done']} of {s['total']}"
