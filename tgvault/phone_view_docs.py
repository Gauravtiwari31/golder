"""Documents for the phone app, as plain data that the page draws with textContent.

The files are untrusted: everything here has a limit, and XML with a DOCTYPE is refused. Each reader is a class with
get(query) -> dict. What does not fit is left out, and `note` says so.

Blocks (Word, PowerPoint, Markdown): {"t": "h" | "p" | "li" | "code" | "img" | "table" | "line", ...}. Text is a list of
runs [text, style, address], style is any of the letters b i u s c (bold, italic, underlined, struck, code).
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import date, datetime, time, timedelta
from pathlib import PurePosixPath
from posixpath import normpath
from time import monotonic
from xml.etree import ElementTree as ET

MB = 2**20
FILE_MAX = 30 * MB
UNPACKED_MAX = 200 * MB
ENTRIES_MAX = 10_000
CELLS_MAX = 400_000             # of one workbook, in memory
ROWS, COLUMNS = 200, 100        # in one answer
CELL_MAX = 2000                 # letters
TEXT = 128 * 1024               # bytes in one answer
PICTURE_MAX = 20 * MB
BLOCKS = 300
SLIDES = 15


class Cannot(Exception):
    """The text says why the file is not shown."""


BROKEN = "This file is damaged or is not what its name says."


def open_document(name: str, data: bytes):
    """data: the whole file, or its first part for text and csv."""
    e = PurePosixPath(name).suffix[1:].lower()
    reader = {"xlsx": Workbook, "xlsm": Workbook, "xls": OldWorkbook, "csv": Csv, "tsv": Csv, "docx": Word, "pptx": Slides,
              "md": Markdown}[e]
    try:
        return reader(data)
    except Cannot:
        raise
    except Exception as e:          # whatever a damaged file makes the libraries do
        raise Cannot(BROKEN) from e


# -------------------------------------------------------------------- safe zip and XML
def open_zip(data: bytes) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise Cannot("This document is protected with a password. Open it with another app.") from None
        raise Cannot(BROKEN) from None
    infos = z.infolist()
    if len(infos) > ENTRIES_MAX or sum(i.file_size for i in infos) > UNPACKED_MAX:      # zipfile never reads more than file_size
        raise Cannot("This document is too large to show here. Open it with another app.")
    for i in infos:
        if i.filename.lower().endswith((".xml", ".rels")):
            with z.open(i) as f:
                check_xml(f.read(65536))
    return z


def check_xml(start: bytes) -> None:
    """A DOCTYPE stands before the first element. Documents never have one, attacks with entities need it."""
    if start[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = start.decode("utf-16", "replace")
    else:
        text = start.decode("latin-1")
    encoding = re.match(r"[^<]{0,4}<\?xml[^>]*encoding\s*=\s*[\"']([\w.-]+)", text)
    if encoding and encoding[1].lower() not in ("utf-8", "utf8", "us-ascii", "ascii", "utf-16", "iso-8859-1", "windows-1252"):
        raise Cannot(BROKEN)
    bare = re.sub(r"<\?.*?\?>|<!--.*?-->", "", text, flags=re.S)
    first = re.search(r"<[A-Za-z_]", bare)
    if first is None and text.strip() or first and "<!" in bare[:first.start()]:
        raise Cannot(BROKEN)


def local(tag) -> str:
    return tag.rpartition("}")[2] if isinstance(tag, str) else ""


def attribute(el, name: str) -> str:
    """By its name without the namespace."""
    return next((v for k, v in el.attrib.items() if local(k) == name), "")


def child(el, *path):
    for name in path:
        el = next((c for c in el if local(c.tag) == name), None) if el is not None else None
    return el


def value(el, *path) -> str:
    el = child(el, *path) if el is not None else None
    return attribute(el, "val") if el is not None else ""


class Package:
    """A Word or PowerPoint file."""
    def __init__(self, data: bytes):
        self.zip = open_zip(data)
        self.names = set(self.zip.namelist())

    def xml(self, name: str):
        if name not in self.names:
            return None
        if self.zip.getinfo(name).file_size > 40 * MB:
            raise Cannot("This document is too large to show here. Open it with another app.")
        return ET.fromstring(self.zip.read(name))

    def links(self, part: str) -> dict[str, str]:
        """relation id -> name inside the zip, or an address on the internet"""
        folder, _, name = part.rpartition("/")
        root, out = self.xml(f"{folder}/_rels/{name}.rels"), {}
        for r in root if root is not None else ():
            target = r.get("Target", "")
            if r.get("TargetMode") != "External":
                target = target[1:] if target.startswith("/") else normpath(f"{folder}/{target}")
            out[r.get("Id")] = target
        return out

    def picture(self, name: str) -> tuple[bytes, str]:
        if name not in self.names or self.zip.getinfo(name).file_size > PICTURE_MAX:
            raise Cannot(BROKEN)
        data = self.zip.read(name)
        return data, picture_type(data)

    def image(self, name: str) -> dict:
        """A block for a picture, or a word for one that a page cannot show (EMF, WMF, TIFF)."""
        if name in self.names and name.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
            return {"t": "img", "part": name}
        return {"t": "p", "r": [["[Picture]", "i"]]}


def picture_type(data: bytes) -> str:
    for start, kind in ((b"\x89PNG", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"), (b"BM", "image/bmp")):
        if data.startswith(start):
            return kind
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise Cannot(BROKEN)


# -------------------------------------------------------------------- numbers and dates as in Excel
MONTHS = "January February March April May June July August September October November December".split()
DAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
DATE_PART = re.compile(r"y+|m+|d+|h+|s+(?:\.0+)?|AM/PM|A/P|\"[^\"]*\"|\\.|\[[^\]]*\]|.", re.I | re.S)


def plain_number(v) -> str:
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return str(v)
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        text = f"{v:.10g}"
        return text.replace("e", "E")
    return str(v)


def shown(v, code: str = "General") -> tuple[str, str]:
    """(text, "n" for things that stand on the right)"""
    if v is None:
        return "", ""
    if isinstance(v, bool):
        return ("TRUE" if v else "FALSE"), ""
    try:
        if isinstance(v, (datetime, date, time, timedelta)):
            return shown_date(v, code), "n"
        if isinstance(v, (int, float)):
            return shown_number(v, code), "n"
    except (ValueError, OverflowError, IndexError):
        return str(v)[:CELL_MAX], "n"
    return str(v)[:CELL_MAX], ""


def shown_date(v, code: str) -> str:
    if isinstance(v, timedelta):
        s = int(v.total_seconds())
        return f"{'-' if s < 0 else ''}{abs(s) // 3600}:{abs(s) // 60 % 60:02d}:{abs(s) % 60:02d}"
    if isinstance(v, date) and not isinstance(v, datetime):
        v = datetime(v.year, v.month, v.day)
    code = code.split(";")[0]
    low = code.lower()
    if isinstance(v, time):
        v = datetime(1900, 1, 1, v.hour, v.minute, v.second)
        low = code = code if "h" in low else "h:mm:ss"
    if low.startswith("[$-f800]") or low in ("general", "", "mm-dd-yy", "m/d/yyyy", "m/d/yy", "m/d/yy h:mm", "m/d/yyyy h:mm"):
        text = f"{v.day} {MONTHS[v.month - 1][:3]} {v.year}"      # Excel shows these in the order of the country. This cannot be misread.
        return text + (f" {v:%H:%M}" if "h" in low or (low in ("general", "") and (v.hour or v.minute)) else "")
    parts, noon = DATE_PART.findall(code), bool(re.search(r"AM/PM|A/P", code, re.I))
    out, after_hour = [], False
    for i, p in enumerate(parts):
        k, n = p[0].lower(), len(p)
        if p.upper() in ("AM/PM", "A/P"):
            out.append("AM" if v.hour < 12 else "PM")
        elif k == "y":
            out.append(f"{v.year:04d}" if n > 2 else f"{v.year % 100:02d}")
        elif k == "d":
            out.append(DAYS[v.weekday()][:None if n > 3 else 3] if n > 2 else f"{v.day:0{n}d}")
        elif k == "h":
            hour = (v.hour % 12 or 12) if noon else v.hour
            out.append(f"{hour:0{min(n, 2)}d}")
            after_hour = True
        elif k == "s":
            out.append(f"{v.second:0{2 if p.lower().startswith('ss') else 1}d}")
        elif k == "m":
            later = next((q[0].lower() for q in parts[i + 1:] if q[0].lower() in "ymdhs"), "")
            if n < 3 and (after_hour or later == "s"):
                out.append(f"{v.minute:0{n}d}")
                after_hour = False
            else:
                out.append(MONTHS[v.month - 1][:None if n > 3 else 3] if n > 2 else f"{v.month:0{n}d}")
        elif k == '"':
            out.append(p[1:-1])
        elif k == "\\":
            out.append(p[1:])
        elif k not in "[@*_":
            out.append(p)
    return "".join(out)


def shown_number(v, code: str) -> str:
    if not code or code.lower() == "general" or code == "@":
        return plain_number(v)
    sections = re.split(r';(?=(?:[^"]*"[^"]*")*[^"]*$)', code)
    pick, sign = sections[0], "-" if v < 0 else ""
    conditions = [re.match(r"\[([<>=]+)(-?[\d.]+)\]", s) for s in sections]
    if any(conditions):                             # for example lakh and crore
        for s, c in zip(sections, conditions):
            if c is None or {">=": v >= float(c[2]), ">": v > float(c[2]), "<": v < float(c[2]), "<=": v <= float(c[2]),
                             "=": v == float(c[2])}.get(c[1], False):
                pick = s
                break
    elif v < 0 and len(sections) > 1:
        pick, sign = sections[1], ""
    elif v == 0 and len(sections) > 2:
        pick = sections[2]
    pick = re.sub(r"\[\$([^\]-]*)[^\]]*\]", lambda m: f'"{m[1]}"', pick)        # [$₹-4009]
    pick = re.sub(r"\[[^\]]*\]|\*.", "", pick)
    pick = re.sub(r"_.", " ", pick)
    words: list[str] = []

    def keep(m) -> str:
        words.append(m[1] if m[1] is not None else m[2])
        return "\x00"
    pick = re.sub(r'"([^"]*)"|\\(.)', keep, pick)
    m = re.search(r"[0#?](?:[0#?,\x00]*[0#?])?(,*)(?:\.([0#?]*))?(,*)(E[+-]0+)?", pick)
    if m is None:                                   # only words
        out = pick
    elif "/" in pick[m.end():m.end() + 3]:
        return plain_number(v)                      # fractions
    else:
        whole = re.split(r"[.E]", m[0])[0]
        inner = [words[pick[:m.start()].count("\x00") + i] for i in range(m[0].count("\x00"))]
        places, x = m[2] or "", abs(v) / 1000 ** len(m[1] + m[3]) * 100 ** pick.count("%")
        if m[4]:
            digits = re.sub(r"E([+-])(\d+)", lambda e: f"E{e[1]}{int(e[2]):0{len(m[4]) - 2}d}", f"{x:.{len(places)}E}")
        else:
            digits = f"{x:.{len(places)}f}"
            if v < 0 and sign and not digits.strip("0."):
                sign = ""                           # -0.001 as 0.00
            for want in reversed(places):           # "0.##" drops zeros at the end
                if want == "0" or not digits.endswith("0"):
                    break
                digits = digits[:-1]
            digits = digits.rstrip(".") if "." in digits else digits
            a, dot, b = digits.partition(".")
            least = whole.count("0")
            a = "" if not least and a == "0" and b else a.zfill(least)
            if "," in inner or re.search(r"[#0],[#0]{2},", whole):
                a = grouped(a, 2)
            elif "," in whole.rstrip(","):
                a = grouped(a, 3)
            digits = a + dot + b
        words = words[:pick[:m.start()].count("\x00")] + words[pick[:m.end()].count("\x00"):]
        out = pick[:m.start()] + digits + pick[m.end():]
    out = re.sub("\x00", lambda _: words.pop(0) if words else "", out)
    return (sign + out).strip()


def grouped(digits: str, step: int) -> str:
    head, tail = digits[:-3], digits[-3:]
    parts = [tail]
    while head:
        parts.insert(0, head[-step:])
        head = head[:-step]
    return ",".join(parts)


# -------------------------------------------------------------------- tables
class Table:
    """Reads rows only as far as somebody has scrolled."""
    note = ""

    def __init__(self, names: list[str]):
        self.names, self.cells = names, 0
        self.known: dict[int, list] = {}
        self.more: dict[int, object] = {}           # the rest of a sheet, None at its end

    def sheet(self, i: int):
        """Yields rows: lists of "text" or ["text", style]."""
        raise NotImplementedError

    def total(self, i: int) -> int:
        """Rows as the file says, 0 if it does not."""
        return 0

    def get(self, q) -> dict:
        i, start = int(q.get("sheet", 0)), max(0, int(q.get("from", 0)))
        if not 0 <= i < len(self.names):
            raise Cannot(BROKEN)
        if i not in self.more:
            self.known[i], self.more[i] = [], self.sheet(i)
        rows, rest, full = self.known[i], self.more[i], False
        while rest is not None and len(rows) < start + ROWS:
            row = next(rest, None) if self.cells < CELLS_MAX else None
            if row is None:
                full = self.cells >= CELLS_MAX
                rest = self.more[i] = None
                break
            while row and row[-1] == "":
                row.pop()
            self.cells += len(row) + 1
            if len(row) > COLUMNS:
                del row[COLUMNS:]
                self.note = f"Only the first {COLUMNS} columns are shown."
            rows.append(row)
        if full:
            self.note = f"Only the first {len(rows):,} rows are shown. Open the file with another app to see all of it."
        return {"type": "table", "sheets": self.names, "sheet": i, "from": start, "rows": rows[start:start + ROWS],
                "known": len(rows), "end": rest is None, "total": self.total(i), "note": self.note}


class Workbook(Table):
    def __init__(self, data: bytes):
        from openpyxl import load_workbook
        open_zip(data).close()                      # the checks
        self.book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        super().__init__([s.title for s in self.book.worksheets])

    def total(self, i: int) -> int:
        return min(self.book.worksheets[i].max_row or 0, 2**20)

    def sheet(self, i: int):
        ws = self.book.worksheets[i]
        if ws.max_column == 1:                      # some programs write the size of the first cell only
            ws.reset_dimensions()
        empty = 0
        for cells in ws.iter_rows(max_col=min(ws.max_column or COLUMNS, COLUMNS) + 1):
            row = []
            for c in cells:
                if c.value is None:
                    row.append("")
                    continue
                text, style = shown(c.value, c.number_format)
                if c.font is not None and c.font.b:
                    style += "b"
                row.append([text, style] if style else text)
            empty = 0 if any(row) else empty + 1
            if empty > 2000:                        # formatted, but nothing in it
                return
            yield row


class OldWorkbook(Table):
    """Excel before 2007."""
    def __init__(self, data: bytes):
        import xlrd
        if data[:2] == b"PK":
            raise Cannot(BROKEN)
        self.xlrd = xlrd
        try:
            self.book = xlrd.open_workbook(file_contents=data, formatting_info=True, on_demand=True, logfile=io.StringIO())
        except NotImplementedError:
            self.book = xlrd.open_workbook(file_contents=data, on_demand=True, logfile=io.StringIO())
        except xlrd.XLRDError as e:
            raise Cannot("This document is protected with a password. Open it with another app." if "encrypted" in str(e) else BROKEN) from e
        super().__init__(self.book.sheet_names())

    def total(self, i: int) -> int:
        return self.book.sheet_by_index(i).nrows

    def sheet(self, i: int):
        x, book, s = self.xlrd, self.book, self.book.sheet_by_index(i)
        for r in range(s.nrows):
            row = []
            for c in s.row(r)[:COLUMNS + 1]:
                v, code, bold = c.value, "General", False
                if c.xf_index is not None and c.xf_index < len(book.xf_list):
                    xf = book.xf_list[c.xf_index]
                    code = book.format_map[xf.format_key].format_str if xf.format_key in book.format_map else code
                    font = book.font_list[xf.font_index] if xf.font_index < len(book.font_list) else None
                    bold = font is not None and (bool(font.bold) or font.weight >= 600)
                if c.ctype in (x.XL_CELL_EMPTY, x.XL_CELL_BLANK):
                    v = None
                elif c.ctype == x.XL_CELL_BOOLEAN:
                    v = bool(v)
                elif c.ctype == x.XL_CELL_ERROR:
                    v = x.error_text_from_code.get(v, "#ERROR")
                elif c.ctype == x.XL_CELL_DATE:
                    try:
                        v = x.xldate_as_datetime(v, book.datemode)
                        v = v.time() if c.value < 1 else v
                    except (x.xldate.XLDateError, OverflowError):
                        pass
                text, style = shown(v, code)
                style += "b" if bold and text else ""
                row.append([text, style] if style else text)
            yield row


class Csv(Table):
    def __init__(self, data: bytes):
        super().__init__(["Table"])
        text = decode(data)
        lines = text[:20000].split("\n")[:30]
        self.text = io.StringIO(text, newline="")
        # The sign that splits the first lines into the most equal columns.
        self.sign = max(",;\t|", key=lambda s: (sum(line.count(s) > 0 and line.count(s) == lines[0].count(s) for line in lines), lines[0].count(s)))
        self.count = text.count("\n") + (not text.endswith("\n"))

    def total(self, i: int) -> int:
        return self.count

    def sheet(self, i: int):
        old = csv.field_size_limit(MB)
        try:
            for row in csv.reader(self.text, delimiter=self.sign):
                yield [[c[:CELL_MAX], "n"] if re.fullmatch(r"\s*-?[\d,]*\.?\d+%?\s*", c) else c[:CELL_MAX] for c in row[:COLUMNS + 1]]
        except csv.Error:
            return
        finally:
            csv.field_size_limit(old)


# -------------------------------------------------------------------- text
def guess(data: bytes) -> str:
    """The encoding of a text. Raises Cannot for something else."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    if data[:3] == b"\xef\xbb\xbf":
        return "utf-8-sig"
    if b"\x00" in data[:8192]:
        raise Cannot("This is not a text file. Open it with another app.")
    try:
        data[:len(data) - 4 if len(data) > 4 else None].decode("utf-8")      # the last letter may be cut
        return "utf-8"
    except UnicodeDecodeError as e:
        if e.end >= len(data) - 8 and e.reason == "unexpected end of data":
            return "utf-8"
        return "cp1252"


def decode(data: bytes) -> str:
    return data.decode(guess(data[:65536]), "replace")


def cut_text(data: bytes, end: bool) -> bytes:
    """Ends at a line, or at least not inside a letter."""
    if end:
        return data
    line = data.rfind(b"\n") + 1
    if line > 0:
        return data[:line]
    while data and data[-1] & 0xC0 == 0x80:
        data = data[:-1]
    return data[:-1] if data and data[-1] & 0x80 else data


def pretty_json(data: bytes) -> str | None:
    if len(data) > 2 * MB:
        return None
    try:
        return json.dumps(json.loads(decode(data)), indent=2, ensure_ascii=False)
    except (ValueError, RecursionError):
        return None


class Blocks:
    """Shared by Word and Markdown."""
    note = ""
    blocks: list

    def get(self, q) -> dict:
        start = max(0, int(q.get("from", 0)))
        return {"type": "blocks", "blocks": self.blocks[start:start + BLOCKS], "from": start, "end": start + BLOCKS >= len(self.blocks),
                "note": self.note}


# Every part has a longest length, or a file full of signs would keep the phone busy for minutes.
INLINE = re.compile(r"(?P<code>`{1,3})(?P<c>[^`].{0,400}?)(?P=code)(?!`)|!\[(?P<alt>[^\]\[]{0,300})\]\([^)]{0,1000}\)"
                    r"|\[(?P<l>[^\]\[]{1,300})\]\((?P<a>[^()\s]{1,1000})(?:\s[^()]{0,300})?\)"
                    r"|(?P<bold>\*\*|__)(?P<b>[^\s*_].{0,600}?)(?P=bold)|(?P<it>[*_])(?P<i>[^*_\s](?:.{0,600}?[^*_\s])?)(?P=it)(?!\w)"
                    r"|~~(?P<s>[^~].{0,300}?)~~|\\(?P<e>[^\w\s])", re.S)


def inline(text: str, until: float, style: str = "", depth: int = 0) -> list:
    """`until`: from then on the rest is taken as it is."""
    if len(text) > 4000:                            # in parts, so that the clock is looked at
        cut = text.rfind(" ", 2000, 4000) + 1 or 4000
        out = []
        while len(text) > 4000 and monotonic() < until:
            out += inline(text[:cut], until, style, depth)
            text = text[cut:]
            cut = text.rfind(" ", 2000, 4000) + 1 or 4000
        return out + (inline(text, until, style, depth) if len(text) <= 4000 else [[text, style]])
    out, at = [], 0
    for m in INLINE.finditer(text) if depth < 5 else ():
        if monotonic() > until:
            break
        if m.start() > at:
            out.append([text[at:m.start()], style])
        at = m.end()
        if m["c"] is not None:
            out.append([m["c"].strip(), style + "c"])
        elif m["l"] is not None:
            web = m["a"] if m["a"].startswith("https://") else ""
            out += [[t, s + "u", web] if web else [t, s] for t, s, *_ in inline(m["l"], until, style, depth + 1)]
        elif m["b"] is not None:
            out += inline(m["b"], until, style + "b", depth + 1)
        elif m["i"] is not None:
            out += inline(m["i"], until, style + "i", depth + 1)
        elif m["s"] is not None:
            out += inline(m["s"], until, style + "s", depth + 1)
        elif m["e"] is not None:
            out.append([m["e"], style])
        else:
            out.append([f"[{m['alt'] or 'Picture'}]", style + "i"])
    if at < len(text):
        out.append([text[at:], style])
    return out


class Markdown(Blocks):
    def __init__(self, data: bytes):
        if len(data) > 2 * MB:
            data, self.note = data[:2 * MB], "Only the first 2 MB are shown."
        self.blocks, lines, i = [], decode(data).replace("\r\n", "\n").split("\n"), 0
        words: list[str] = []
        until = monotonic() + 3

        def flush() -> None:
            if words:
                self.blocks.append({"t": "p", "r": inline(" ".join(words), until)})
                words.clear()
        while i < len(lines):
            if len(self.blocks) > 50_000:
                self.note = "Only the first part of this file is shown."
                break
            line = lines[i]
            i += 1
            if m := re.match(r"\s{0,3}(```+|~~~+)", line):
                flush()
                code = []
                while i < len(lines) and not lines[i].strip().startswith(m[1]):
                    code.append(lines[i])
                    i += 1
                i += 1
                self.blocks.append({"t": "code", "text": "\n".join(code)})
            elif m := re.match(r"\s{0,3}(#{1,6})\s+(.*?)\s*#*$", line):
                flush()
                self.blocks.append({"t": "h", "n": len(m[1]), "r": inline(m[2], until)})
            elif words and re.fullmatch(r"\s{0,3}(=+|-{2,})\s*", line):
                self.blocks.append({"t": "h", "n": 1 if "=" in line else 2, "r": inline(" ".join(words), until)})
                words.clear()
            elif re.fullmatch(r"\s{0,3}([-*_])(\s*\1){2,}\s*", line):
                flush()
                self.blocks.append({"t": "line"})
            elif m := re.match(r"(\s*)([-*+]|\d{1,9}[.)])\s+(.*)", line):
                flush()
                text = [m[3]]
                while i < len(lines) and lines[i].strip() and not re.match(r"\s*([-*+]|\d{1,9}[.)])\s|\s{0,3}(#|```|~~~|>)", lines[i]):
                    text.append(lines[i].strip())
                    i += 1
                mark = "•" if m[2] in "-*+" else m[2]
                if box := re.match(r"\[([ xX])\]\s+", text[0]):
                    mark, text[0] = "☐" if box[1] == " " else "☑", text[0][box.end():]
                self.blocks.append({"t": "li", "n": min(8, len(m[1].expandtabs(4)) // 2), "m": mark, "r": inline(" ".join(text), until)})
            elif line.lstrip().startswith("|") and i < len(lines) and re.fullmatch(r"\s*\|?[\s:|-]+-[\s:|-]*", lines[i]):
                flush()
                rows, i = [line], i + 1
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    rows.append(lines[i])
                    i += 1
                cells = [[c.strip() for c in re.split(r"(?<!\\)\|", r.strip().strip("|"))] for r in rows]
                self.blocks.append({"t": "table", "rows": [[{"b": [{"t": "p", "r": inline(c, until, "" if n else "b")}]} for c in row]
                                                          for n, row in enumerate(cells)]})
            elif line.lstrip().startswith(">"):
                flush()
                self.blocks.append({"t": "p", "q": 1, "r": inline(line.lstrip()[1:].strip(), until)})
            elif line.strip():
                words.append(line.strip())
            else:
                flush()
        flush()


# -------------------------------------------------------------------- Word
def add_run(runs: list, text: str, style: str, link: str = "") -> None:
    if text and runs and runs[-1][1:] == ([style, link] if link else [style]):
        runs[-1][0] += text
    elif text:
        runs.append([text, style, link] if link else [text, style])


def roman(n: int) -> str:
    out = ""
    for v, s in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"),
                 (5, "v"), (4, "iv"), (1, "i")):
        out += s * (n // v)
        n %= v
    return out


def numeral(n: int, kind: str) -> str:
    if "Letter" in kind:
        text = chr(97 + (n - 1) % 26) * (1 + (n - 1) // 26)
    elif "Roman" in kind:
        text = roman(n % 4000)
    else:
        return f"{n:02d}" if kind == "decimalZero" else str(n)
    return text.upper() if kind.startswith("upper") else text


class Word(Blocks):
    MAIN = "word/document.xml"

    def __init__(self, data: bytes):
        self.package = p = Package(data)
        if self.MAIN not in p.names:
            raise Cannot(BROKEN)
        self.links = p.links(self.MAIN)
        self.read_styles()
        self.read_lists()
        self.counts: dict[tuple, int] = {}
        self.blocks = []
        with p.zip.open(self.MAIN) as f:            # one paragraph or table at a time, so a long document needs little memory
            depth = 0
            for event, el in ET.iterparse(f, ("start", "end")):
                depth += 1 if event == "start" else -1
                if event == "end" and depth == 2:
                    self.blocks += self.block(el)
                    el.clear()
                    if len(self.blocks) > 20_000:
                        self.note = "Only the first part of this document is shown."
                        break

    def picture(self, name: str):
        return self.package.picture(name)

    def read_styles(self) -> None:
        self.headings: dict[str, int] = {}
        self.style_lists: dict[str, tuple] = {}
        root = self.package.xml("word/styles.xml")
        for s in root if root is not None else ():
            if local(s.tag) != "style" or attribute(s, "type") != "paragraph":
                continue
            sid, name, base = attribute(s, "styleId"), value(s, "name").lower(), value(s, "basedOn")
            if m := re.fullmatch(r"heading ([1-9])", name):
                self.headings[sid] = int(m[1])
            elif name in ("title", "subtitle"):
                self.headings[sid] = 1 if name == "title" else 3
            elif base in self.headings:
                self.headings[sid] = self.headings[base]
            num = child(s, "pPr", "numPr")
            if num is not None:
                self.style_lists[sid] = value(num, "numId"), int(value(num, "ilvl") or 0)
            elif base in self.style_lists:
                self.style_lists[sid] = self.style_lists[base]

    def read_lists(self) -> None:
        self.lists: dict[tuple, tuple] = {}         # (numId, level) -> (kind, text, start)
        root, kinds = self.package.xml("word/numbering.xml"), {}
        for el in root if root is not None else ():
            if local(el.tag) == "abstractNum":
                kinds[attribute(el, "abstractNumId")] = {
                    int(attribute(lv, "ilvl") or 0): (value(lv, "numFmt") or "decimal", value(lv, "lvlText"), int(value(lv, "start") or 1))
                    for lv in el if local(lv.tag) == "lvl"}
            elif local(el.tag) == "num":
                for level, what in kinds.get(value(el, "abstractNumId"), {}).items():
                    self.lists[attribute(el, "numId"), level] = what

    def marker(self, num: str, level: int) -> str:
        kind, text, start = self.lists.get((num, level), ("bullet", "", 1))
        if kind in ("bullet", "none"):
            return "•" if kind == "bullet" else ""
        self.counts[num, level] = self.counts.get((num, level), start - 1) + 1
        for deeper in [k for k in self.counts if k[0] == num and k[1] > level]:
            del self.counts[deeper]

        def fill(m) -> str:
            lv = int(m[1]) - 1
            what = self.lists.get((num, lv), (kind, "", 1))
            return numeral(self.counts.get((num, lv), what[2]), what[0])
        return re.sub(r"%(\d)", fill, text or "%1.")

    def block(self, el) -> list[dict]:
        tag = local(el.tag)
        if tag == "p":
            return self.paragraph(el)
        if tag == "tbl":
            return [self.table(el)]
        if tag in ("sdt", "sdtContent", "customXml", "ins", "txbxContent", "body"):
            return [b for c in el for b in self.block(c)]
        return []

    def table(self, el) -> dict:
        rows = []
        for tr in (r for c in el for r in ([c] if local(c.tag) == "tr" else c.iter() if local(c.tag) == "sdt" else ()) if local(r.tag) == "tr"):
            row = []
            for tc in (t for t in tr.iter() if local(t.tag) == "tc") if not any(local(x.tag) == "tbl" for x in tr.iter()) else \
                    (t for t in tr if local(t.tag) == "tc"):
                cell = {"b": [b for c in tc for b in self.block(c)]}
                if (span := value(tc, "tcPr", "gridSpan")).isdigit():
                    cell["s"] = min(100, int(span))
                row.append(cell)
            rows.append(row[:COLUMNS])
        return {"t": "table", "rows": rows}

    def paragraph(self, el) -> list[dict]:
        style = child(el, "pPr")
        sid, num = value(style, "pStyle"), child(style, "numPr") if style is not None else None
        runs, extra = [], []
        self.runs(el, runs, extra, "", 0)
        out: list[dict] = []
        if runs and any(r[0].strip() for r in runs):
            b = {"t": "p", "r": runs}
            item = (value(num, "numId"), int(value(num, "ilvl") or 0)) if num is not None else self.style_lists.get(sid)
            level = value(style, "outlineLvl")
            if sid in self.headings or level.isdigit() and int(level) < 9:
                b |= {"t": "h", "n": self.headings.get(sid) or int(level) + 1}
                if item and item[0] != "0" and (mark := self.marker(*item)):
                    runs.insert(0, [mark + " ", ""])
            elif item and item[0] != "0":
                b |= {"t": "li", "n": min(8, item[1]), "m": self.marker(*item)}
            if (side := value(style, "jc")) in ("center", "right", "end"):
                b["a"] = "center" if side == "center" else "right"
            out.append(b)
        return out + extra

    def runs(self, el, runs: list, extra: list, link: str, depth: int) -> None:
        if depth > 30:
            return
        for c in el:
            tag = local(c.tag)
            if tag == "r":
                rp = child(c, "rPr")
                style = "".join(s for s, name in (("b", "b"), ("i", "i"), ("u", "u"), ("s", "strike")) if rp is not None
                                and child(rp, name) is not None and value(rp, name) not in ("0", "false", "none"))
                for x in c:
                    kind = local(x.tag)
                    if kind == "t":
                        add_run(runs, x.text or "", style, link)
                    elif kind in ("tab", "br", "cr"):
                        add_run(runs, "\t" if kind == "tab" else "\n", style, link)
                    elif kind in ("drawing", "pict", "object", "AlternateContent"):
                        self.drawing(x, extra)
            elif tag == "hyperlink":
                target = self.links.get(attribute(c, "id"), "")
                self.runs(c, runs, extra, target if target.startswith("https://") else "", depth + 1)
            elif tag in ("ins", "smartTag", "sdt", "sdtContent", "fldSimple", "customXml", "moveTo"):
                self.runs(c, runs, extra, link, depth + 1)
            elif tag in ("oMath", "oMathPara"):
                add_run(runs, "".join(t.text or "" for t in c.iter() if local(t.tag) == "t"), "i")

    def drawing(self, el, extra: list) -> None:
        if local(el.tag) == "AlternateContent":     # the same thing twice, for new and for old programs
            el = child(el, "Choice") if child(el, "Choice") is not None else el
        for x in el.iter():
            if local(x.tag) in ("blip", "imagedata"):
                target = self.links.get(attribute(x, "embed") or attribute(x, "id"), "")
                extra.append(self.package.image(target))
            elif local(x.tag) == "txbxContent":
                extra += self.block(x)


# -------------------------------------------------------------------- PowerPoint
class Slides:
    MAIN = "ppt/presentation.xml"
    note = ""

    def __init__(self, data: bytes):
        self.package = p = Package(data)
        root = p.xml(self.MAIN)
        if root is None:
            raise Cannot(BROKEN)
        links, order = p.links(self.MAIN), child(root, "sldIdLst")
        ids = [next((v for k, v in s.attrib.items() if k.endswith("}id")), "") for s in order] if order is not None else []
        self.slides = [links[i] for i in ids if links.get(i) in p.names]

    def picture(self, name: str):
        return self.package.picture(name)

    def get(self, q) -> dict:
        start = max(0, int(q.get("from", 0)))
        return {"type": "slides", "count": len(self.slides), "from": start, "end": start + SLIDES >= len(self.slides), "note": self.note,
                "slides": [self.slide(n) for n in self.slides[start:start + SLIDES]]}

    def slide(self, name: str) -> dict:
        links, out = self.package.links(name), {"title": [], "blocks": []}
        try:
            tree = child(self.package.xml(name), "cSld", "spTree")
        except ET.ParseError:
            return out | {"blocks": [{"t": "p", "r": [["This slide is damaged.", "i"]]}]}
        for shape in tree if tree is not None else ():
            self.shape(shape, links, out, 0)
        return out

    def shape(self, el, links: dict, out: dict, depth: int) -> None:
        tag = local(el.tag)
        if tag == "AlternateContent":
            tag, el = "grpSp", child(el, "Choice") if child(el, "Choice") is not None else el
        if tag == "grpSp" and depth < 10:
            for c in el:
                self.shape(c, links, out, depth + 1)
        elif tag == "pic":
            blip = child(el, "blipFill", "blip")
            if blip is not None:
                out["blocks"].append(self.package.image(links.get(attribute(blip, "embed"), "")))
        elif tag == "graphicFrame":
            table = child(el, "graphic", "graphicData", "tbl")
            rows = [[{"b": self.text(child(tc, "txBody"), False)} for tc in tr if local(tc.tag) == "tc"][:COLUMNS]
                    for tr in table if local(tr.tag) == "tr"] if table is not None else []
            out["blocks"].append({"t": "table", "rows": rows} if rows else {"t": "p", "r": [["[Chart]", "i"]]})
        elif tag == "sp" and (body := child(el, "txBody")) is not None:
            place = child(el, "nvSpPr", "nvPr", "ph")
            kind = place.get("type", "body") if place is not None else ""
            if kind in ("title", "ctrTitle") and not out["title"]:
                out["title"] = [r for b in self.text(body, False) for r in b["r"]]
            elif kind not in ("sldNum", "dt", "ftr"):
                out["blocks"] += self.text(body, kind in ("body", "obj"))

    def text(self, body, points: bool) -> list[dict]:
        out = []
        for p in body if body is not None else ():
            if local(p.tag) != "p":
                continue
            runs, props = [], child(p, "pPr")
            for r in p:
                if local(r.tag) in ("r", "fld"):
                    rp, t = child(r, "rPr"), child(r, "t")
                    style = "".join(s for s, k in (("b", "b"), ("i", "i")) if rp is not None and rp.get(k) in ("1", "true"))
                    add_run(runs, (t.text or "") if t is not None else "", style)
                elif local(r.tag) == "br":
                    add_run(runs, "\n", "")
            if not any(r[0].strip() for r in runs):
                continue
            level = int(props.get("lvl", 0)) if props is not None and props.get("lvl", "0").isdigit() else 0
            if points and (props is None or child(props, "buNone") is None):
                out.append({"t": "li", "n": min(8, level), "m": "•", "r": runs})
            else:
                out.append({"t": "p", "r": runs})
        return out


# -------------------------------------------------------------------- what is in a zip
def list_zip(file, size: int) -> dict:
    """file: seekable, so only the end of a large zip has to be fetched."""
    file.seek(max(0, size - 66_000))
    tail = file.read()
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or len(tail) < end + 22:
        raise Cannot(BROKEN)
    if int.from_bytes(tail[end + 12:end + 16], "little") > 16 * MB:
        raise Cannot("There are too many files in this archive to list them here. Open it with another app.")
    file.seek(0)
    try:
        with zipfile.ZipFile(file) as z:
            infos = z.infolist()
    except (zipfile.BadZipFile, NotImplementedError, ValueError) as e:
        raise Cannot(BROKEN) from e
    files = [i for i in infos if not i.is_dir()]
    return {"type": "zip", "count": len(files), "bytes": sum(i.file_size for i in files), "locked": any(i.flag_bits & 1 for i in files),
            "files": [[i.filename, i.file_size] for i in sorted(files, key=lambda i: i.filename.casefold())[:ENTRIES_MAX // 2]],
            "note": f"Only the first {ENTRIES_MAX // 2:,} files are listed." if len(files) > ENTRIES_MAX // 2 else ""}
