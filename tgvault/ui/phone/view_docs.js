"use strict";
// Tables, documents, slides, text and archives. phone_view_docs.py reads the file, here it is only drawn, always with
// textContent. Everything comes in parts, and long things are in the page only where the screen is.

async function showDocument(entry, body) {
  const kind = kindOf(entry.name), ask = query => getView(`doc/${entry.id}?${new URLSearchParams(query)}`, viewer.stop.signal).then(r => r.json());
  const plain = kind === "text" && /\.md$/i.test(entry.name) || /\.(json|ipynb)$/i.test(entry.name);
  viewer.leave = () => quiet("close_file");
  const open = async query => {
    body.replaceChildren();
    const first = await loading(body, entry, () => ask(query), { again: () => open(query) });
    if (!first) return;
    if (first.type === "table") new Grid(body, first, ask);
    else if (first.type === "zip") showArchive(body, first);
    else if (first.type === "text") showText(body, entry, first, from => ask({ ...query, from }));
    else showBlocks(body, entry, first, from => ask({ ...query, from }));
  };
  if (plain) {
    const b = viewTool("code", "Show as it is stored", () => {
      const on = b.ariaPressed !== "true";
      b.ariaPressed = String(on);
      $("view-tools").querySelector("[data-wrap]")?.remove();
      open(on ? { plain: 1 } : {});
    });
    b.ariaPressed = "false";
  }
  await open({});
}

function cutNote(note) { return make("div", "cut", note); }

// Calls more() when the end of what is there comes near. more() answers whether there can be still more.
function endless(box, more) {
  let busy = false, over = false;
  const look = async () => {
    if (busy || over || !box.isConnected || box.scrollHeight - box.scrollTop - box.clientHeight > box.clientHeight * 3) return;
    busy = true;
    try { over = !await more(); } catch (e) {
      over = true;
      if (!viewer.stop.signal.aborted) {
        const b = make("button", "", "Try again");
        b.addEventListener("click", () => { fail.remove(); over = false; look(); });
        const fail = cutNote(e instanceof ViewError ? e.message + " " : "The next part could not be read. ");
        fail.append(b);
        box.append(fail);
      }
    }
    busy = false;
    requestAnimationFrame(look);
  };
  box.addEventListener("scroll", look, { passive: true });
  look();
}

// ---------------------------------------------------------------- tables
// The first row and the first column stay where they are. Only the cells on the screen are in the page.
const letters = i => (i > 25 ? letters(Math.floor(i / 26) - 1) : "") + String.fromCharCode(65 + i % 26);

class Grid {
  constructor(body, first, ask) {
    Object.assign(this, { body, ask, stop: viewer.stop.signal });
    this.box = make("div", "grid");
    this.box.tabIndex = 0;
    this.inside = make("div", "grid-in");
    this.head = make("div", "grid-head");
    this.box.append(this.inside);
    this.line = make("div", "grid-line");                           // the whole text of the cell that was tapped
    this.tabs = make("div", "grid-tabs scroll");
    this.tabs.role = "tablist";
    body.append(this.box, this.line, this.tabs);
    this.line.hidden = true;
    this.tabs.hidden = first.sheets.length < 2;
    first.sheets.forEach((name, i) => {
      const b = make("button", "chip", name);
      b.role = "tab";
      b.addEventListener("click", () => this.open(i));
      this.tabs.append(b);
    });
    let asked = 0;
    this.box.addEventListener("scroll", () => { asked ||= requestAnimationFrame(() => { asked = 0; this.draw(); }); }, { passive: true });
    this.box.addEventListener("click", ev => this.pick(ev.target.closest("[data-c]")));
    new ResizeObserver(() => { if (this.rows) this.draw(); }).observe(this.box);
    this.open(first.sheet, first);
  }

  async open(sheet, first) {
    this.sheet = sheet;
    [...this.tabs.children].forEach((b, i) => { b.ariaSelected = String(i === sheet); if (i === sheet) b.scrollIntoView({ inline: "center", block: "nearest" }); });
    this.rows = null;
    this.live = new Map();
    this.parts = new Map();
    this.chosen = null;
    this.line.hidden = true;
    this.inside.replaceChildren();
    this.body.querySelector(".cut")?.remove();
    first ||= await loading(this.body, viewer.entry, () => this.ask({ sheet }), { again: () => this.open(sheet) });
    if (!first || this.sheet !== sheet) return;
    if (!first.known) return this.inside.append(emptyState("sheet", "Empty", first.sheets.length > 1 ? "There is nothing in this sheet." : "There is nothing in this table."));
    this.measure(first);
    this.parts.set(0, true);
    this.take(first);
    this.box.scrollTo(0, 0);
    this.draw();
  }

  // Widths from the first rows. A large font on the phone makes the letters larger, but not lengths in em and not the
  // font size a script reads, so a real cell is measured.
  measure({ rows }) {
    const probe = make("div", "grid-row"), cell = make("span", "probe", "0".repeat(20));
    probe.append(cell);
    this.inside.append(probe);
    const pen = make("canvas").getContext("2d"), style = getComputedStyle(cell), widths = [];
    pen.font = `${style.fontSize} ${style.fontFamily}`;
    const zoom = Math.max(1, (cell.offsetWidth - 21) / pen.measureText(cell.textContent).width);
    this.high = cell.offsetHeight;                                 // not getBoundingClientRect: the viewer is still growing
    this.box.style.setProperty("--row", this.high + "px");
    this.unit = pen.measureText("0").width * zoom;
    probe.remove();
    for (const row of rows) row.forEach((c, i) => {
      const [t, bold] = typeof c === "string" ? [c, 1] : [c[0], c[1].includes("b") ? 1.1 : 1];
      widths[i] = Math.max(widths[i] || 48, Math.min(260, pen.measureText(t.slice(0, 60)).width * bold * zoom + 22));
    });
    for (let i = 0; i < widths.length; i++) widths[i] = Math.ceil(widths[i] || 64);
    widths[0] = Math.min(widths[0], Math.max(96, this.box.clientWidth * .32));
    this.widths = widths;
  }

  take(part) {
    this.rows ||= [];
    this.total = Math.min(400000, part.end ? part.known : Math.max(part.total, part.known + 1));
    this.numbers = Math.ceil(String(this.total).length * this.unit + 18);
    part.rows.forEach((row, i) => { this.rows[part.from + i] = row; });
    for (const row of part.rows) for (let i = this.widths.length; i < row.length; i++) this.widths.push(110);
    this.lefts = [];
    let x = this.numbers;
    for (const w of this.widths) { this.lefts.push(x); x += w; }
    this.width = x;
    this.inside.style.width = x + "px";
    this.inside.style.height = (this.total + 1) * this.high + "px";
    if (part.note && !this.body.querySelector(".cut")) this.body.append(cutNote(part.note));
    for (const el of this.live.values()) el.remove();
    this.live.clear();
  }

  async more(k) {
    if (this.parts.has(k)) return;
    this.parts.set(k, true);
    const sheet = this.sheet;
    try {
      const part = await this.ask({ sheet, from: k * 200 });
      if (this.sheet === sheet) { this.take(part); this.draw(); }
    } catch (e) {
      if (this.stop.aborted || this.sheet !== sheet) return;
      setTimeout(() => { this.parts.delete(k); if (!this.stop.aborted) this.draw(); }, 3000);
      toast(e instanceof ViewError ? e.message : "The next rows could not be read.");
    }
  }

  cell(row, r, c) {
    const v = row?.[c], el = make("span", "", typeof v === "string" || !v ? v || "" : v[0]);
    if (v && typeof v !== "string") el.className = v[1].includes("n") ? v[1].includes("b") ? "n b" : "n" : "b";
    el.dataset.c = c;
    el.dataset.r = r;
    el.style.width = this.widths[c] + "px";
    if (c) el.style.left = this.lefts[c] + "px"; else { el.classList.add("first"); el.style.left = this.numbers + "px"; }
    if (this.chosen === r + ":" + c) el.classList.add("on");
    return el;
  }

  row(r, c0, c1) {
    const el = make("div", "grid-row"), row = this.rows[r], number = make("span", "number", String(r + 1));
    el.style.width = this.width + "px";
    number.style.width = this.numbers + "px";
    el.append(number, this.cell(row, r, 0));
    for (let c = Math.max(1, c0); c <= c1; c++) el.append(this.cell(row, r, c));
    return el;
  }

  draw() {
    if (!this.rows || !this.box.clientHeight) return;
    const { scrollTop, scrollLeft, clientHeight, clientWidth } = this.box, high = this.high;
    const r0 = Math.max(1, Math.floor(scrollTop / high) - 6), r1 = Math.min(this.total - 1, Math.ceil((scrollTop + clientHeight) / high) + 6);
    let c0 = 1, c1 = this.widths.length - 1;
    while (c0 < c1 && this.lefts[c0] + this.widths[c0] < scrollLeft - 200) c0++;
    while (c1 > c0 && this.lefts[c1] > scrollLeft + clientWidth + 200) c1--;
    const columns = c0 + ":" + c1;
    if (columns !== this.columns || !this.head.isConnected || !this.live.size) {
      this.columns = columns;
      for (const el of this.live.values()) el.remove();
      this.live.clear();
      const names = make("div", "grid-row names"), corner = make("span", "number", "");
      corner.style.width = this.numbers + "px";
      names.style.width = this.width + "px";
      names.append(corner);
      for (const c of [0, ...Array.from({ length: Math.max(0, c1 - c0 + 1) }, (_, i) => c0 + i)]) {
        if (c >= this.widths.length || (!c && names.children.length > 1)) continue;
        const el = this.cell(null, "", c);
        el.textContent = letters(c);
        delete el.dataset.c;
        names.append(el);
      }
      this.head.replaceChildren(names, this.row(0, c0, c1));
      this.inside.prepend(this.head);
    }
    for (const [r, el] of this.live) if (r < r0 || r > r1) { el.remove(); this.live.delete(r); }
    for (let r = r0; r <= r1; r++) {
      if (this.live.has(r)) continue;
      const el = this.row(r, c0, c1);
      if (!this.rows[r]) { el.classList.add("missing"); }
      el.style.transform = `translateY(${(r + 1) * high}px)`;
      this.live.set(r, el);
      this.inside.append(el);
    }
    clearTimeout(this.asking);                                      // only for where the finger stops
    this.asking = setTimeout(() => { for (let k = Math.floor(r0 / 200); k <= Math.floor(r1 / 200); k++) if (!this.rows[k * 200]) this.more(k); }, this.rows[r0] ? 0 : 160);
  }

  pick(el) {
    this.box.querySelector(".on")?.classList.remove("on");
    const key = el && el.dataset.r + ":" + el.dataset.c, same = !el || key === this.chosen || !el.textContent;
    this.chosen = same ? null : key;
    this.line.hidden = same;
    if (same) return;
    el.classList.add("on");
    this.line.replaceChildren(make("b", "", letters(+el.dataset.c) + (+el.dataset.r + 1)), make("span", "", el.textContent));
  }
}

// ---------------------------------------------------------------- Word, Markdown, PowerPoint
function putRuns(el, runs) {
  for (const [t, style, address] of runs) {
    if (address) {
      const a = make("button", "link-in", t);
      a.addEventListener("click", async () => {                     // the document is not trusted, so the address is shown first
        if (!await ask(`Open this address in the browser?\n\n${address}`, "Open")) return;
        const link = make("a");
        Object.assign(link, { href: address, target: "_blank", rel: "noreferrer" });
        link.click();
      });
      el.append(a);
    } else if (style) el.append(make("span", [...style].map(s => "s-" + s).join(" "), t));
    else el.append(t);
  }
  return el;
}

function drawBlock(b, entry) {
  if (b.t === "h") { const el = putRuns(make("h" + Math.min(6, b.n + 1)), b.r); el.style.textAlign = b.a || ""; return el; }
  if (b.t === "p") { const el = putRuns(make("p", b.q ? "quote" : ""), b.r); el.style.textAlign = b.a || ""; return el; }
  if (b.t === "li") {
    const el = make("div", "li"), words = make("span");
    el.role = "listitem";
    el.style.paddingLeft = b.n * 20 + "px";
    el.append(make("i", "", b.m), putRuns(words, b.r));
    return el;
  }
  if (b.t === "code") return make("pre", "scroll", b.text);
  if (b.t === "line") return make("hr");
  if (b.t === "img") {
    const img = new Image();
    img.alt = "Picture in the document";
    img.loading = "lazy";
    img.src = `view/doc/${entry.id}?part=${encodeURIComponent(b.part)}`;
    img.addEventListener("error", () => img.replaceWith(make("p", "s-i", "[Picture]")));
    return img;
  }
  if (b.t === "table") {
    const box = make("div", "scroll table"), table = make("table");
    for (const row of b.rows) {
      const tr = make("tr");
      for (const cell of row) {
        const td = make("td");
        if (cell.s) td.colSpan = cell.s;
        td.append(...cell.b.map(x => drawBlock(x, entry)));
        tr.append(td);
      }
      table.append(tr);
    }
    box.append(table);
    return box;
  }
  return make("p");
}

function showBlocks(body, entry, first, next) {
  const box = make("div", "paper"), slides = first.type === "slides";
  let from = 0;
  if (first.note) box.append(cutNote(first.note));
  const add = part => {
    const list = slides ? part.slides : part.blocks;
    list.forEach((b, i) => {
      if (!slides) return box.append(drawBlock(b, entry));
      const card = make("section", "slide-card");
      card.ariaLabel = `Slide ${part.from + i + 1}`;
      card.append(make("small", "", `${part.from + i + 1} of ${part.count}`), putRuns(make("h2"), b.title), ...b.blocks.map(x => drawBlock(x, entry)));
      box.append(card);
    });
    from = part.from + list.length;
    return !part.end;
  };
  body.append(box);
  let more = add(first);
  if (!from) return body.replaceChildren(emptyState(kindOf(entry.name), "Empty", "There is no text in this document."));
  if (slides) text($("view-note"), `${first.count} ${first.count === 1 ? "slide" : "slides"}, text and pictures only`);
  endless(box, async () => more && (more = add(await next(from))));
}

// ---------------------------------------------------------------- text and code
function showText(body, entry, first, next) {
  const code = kindOf(entry.name) === "code", even = code || /\.(log|srt|vtt|ini|cfg|conf|nfo|md)$/i.test(entry.name);
  const box = make("div", `lines${code ? " numbered" : ""}${even ? " even" : ""}`), inside = make("div");
  let count = 0, last = null, open = false, longest = 0, from = first.next, wrap = !code;
  if (!first.text && from == null) return body.append(emptyState(kindOf(entry.name), "Empty", "There is nothing in this file."));
  const add = words => {                                            // parts of 100 lines, the ones off the screen cost nothing
    const lines = words.replace(/\r\n?/g, "\n").split("\n"), ends = lines.at(-1) === "";
    if (ends) lines.pop();
    let part = null;
    for (const line of lines) {
      longest = Math.max(longest, line.length + (line.match(/[^\x00-\xff]/g)?.length || 0) + (line.match(/\t/g)?.length || 0) * 3);
      if (open && last) { last.append(line); open = false; continue; }
      if (!part || part.children.length === 100) { part = make("div", "part"); inside.append(part); }
      last = make("div", "", line || "\n");
      last.dataset.n = ++count;
      part.append(last);
    }
    open = !ends;
  };
  const look = () => {
    box.classList.toggle("wrap", wrap);
    inside.style.width = wrap ? "" : `max(100%, calc(${longest + 2}ch + 5em))`;
    box.style.setProperty("--digits", Math.max(2, String(count).length) + "ch");
  };
  if (first.note) body.append(cutNote(first.note));
  add(first.text);
  box.append(inside);
  body.append(box);
  if (even) {
    const b = viewTool("text", "Wrap long lines", () => { wrap = !wrap; b.ariaPressed = String(wrap); look(); });
    b.dataset.wrap = 1;
    b.ariaPressed = String(wrap);
  }
  look();
  endless(box, async () => {
    if (from == null) return false;
    const part = await next(from);
    add(part.text);
    from = part.next;
    look();
    return from != null;
  });
}

// ---------------------------------------------------------------- archives
function showArchive(body, zip) {
  const box = make("div", "paper archive");
  text($("view-note"), `${many(zip.count, "file")}, ${size(zip.bytes)} unpacked`);
  if (!zip.count) return body.append(emptyState("zip", "Empty", "There are no files in this archive."));
  if (zip.locked) box.append(cutNote("The files in this archive are protected with a password."));
  if (zip.note) box.append(cutNote(zip.note));
  zip.files.sort((a, b) => collator.compare(a[0], b[0]));
  let at = 0;
  body.append(box);
  endless(box, async () => {
    for (const [path, bytes] of zip.files.slice(at, at + 100)) {
      const row = make("div", "item"), words = make("span", "text"), cut = path.lastIndexOf("/") + 1;
      words.append(make("span", "", path.slice(cut)), make("small", "", [size(bytes), path.slice(0, Math.max(0, cut - 1))].filter(Boolean).join(" · ")));
      row.append(tile(kindOf(path)), words);
      box.append(row);
    }
    at += 100;
    return at < zip.files.length;
  });
  box.append(make("p", "hint", "To take files out, save the archive to the phone or open it with another app."));
}
