"use strict";
// Tools for long lists: sorting, a list that keeps only the visible rows in the page, pictures and symbols.

const KIND_NAMES = { all: "All", photo: "Photos", video: "Videos", audio: "Audio", document: "Documents", archive: "Archives", other: "Other" };
const ORDERS = {
  name: ["Name", "A to Z"], "-name": ["Name", "Z to A"],
  "-time": ["Date", "Newest first"], time: ["Date", "Oldest first"],
  "-size": ["Size", "Largest first"], size: ["Size", "Smallest first"],
  kind: ["Type", "Type, A to Z"], "-kind": ["Type", "Type, Z to A"],
};

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });     // "file 2" before "file 10", also in Hindi
const ending = e => e.name.includes(".") ? e.name.split(".").pop().toLowerCase() : "";

// order: a key of ORDERS. Folders come first in every order, and names decide between equal files.
function sorted(entries, order) {
  const back = order.startsWith("-") ? -1 : 1, by = order.replace("-", "");
  const names = (a, b) => collator.compare(a.name, b.name);
  const compare = by === "time" || by === "size" ? (a, b) => a[by] - b[by]
    : by === "kind" ? (a, b) => collator.compare(ending(a), ending(b)) : names;
  return [...entries].sort((a, b) => b.dir - a.dir || (a.dir && by === "kind" ? 0 : back * compare(a, b)) || names(a, b));
}

// What scrolls this element: a box around it or the whole page.
function scroller(el) {
  for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowY)) return p;
  return document.scrollingElement;
}

const longLists = [];

// Shows any number of entries but keeps only those near the screen in the page.
class LongList {
  // make(entry, grid) returns a new element, paint(element, entry) shows what may change while it is there.
  // cells: the narrowest cell of the grid for each size that can be chosen, gap: between two cells.
  constructor(box, { make, paint, cells = { small: 84, medium: 104, large: 160 }, gap = 10 }) {
    Object.assign(this, { box, make, paint, cells, gap, tiles: [], live: new Map(), height: 0, count: 0, groups: null, grid: false, drawn: { at: 0, above: 0, pace: 0 } });
    longLists.push(this);
    let asked = 0;
    const soon = () => { asked ||= requestAnimationFrame(() => { asked = 0; this.draw(); }); };
    document.addEventListener("scroll", soon, { capture: true, passive: true });
    new ResizeObserver(() => { if (this.groups && box.clientWidth && box.clientWidth !== this.width) this.show(this.groups, this.grid); }).observe(box);
  }

  // groups: [{ key, title, note, items }]. A group without a title has no heading.
  show(groups, grid) {
    const held = this.anchor();
    if (grid !== this.grid) this.clear();
    this.box.classList.toggle("cells", grid);
    Object.assign(this, { groups, grid, width: this.box.clientWidth });
    if (!this.width) return;                                // not on screen: the observer calls again
    this.measure();
    const { row, head, cell, gap, columns } = this.sizes, tiles = [];
    let top = 0, at = 0;
    for (const g of groups) {
      if (g.title) { tiles.push({ key: "#" + (g.key || g.title), title: g.title, note: g.note, top, left: 0, height: head }); top += head; }
      g.items.forEach((e, i) => {
        const col = i % columns;
        tiles.push({ key: e.id || e.path, e, at: at++, top: top + (i - col) / columns * (row + gap), left: col * (cell + gap), height: row });
      });
      top += Math.ceil(g.items.length / columns) * (row + gap);
    }
    this.tiles = tiles;
    this.count = at;
    this.height = top;
    this.box.style.height = top + "px";
    if (held) this.hold(held);
    this.draw();
  }

  // Heights depend on the phone's font size, so an example is measured.
  measure() {
    const wide = this.width, gap = this.grid ? this.gap : 0;
    const columns = this.grid ? Math.max(2, Math.floor((wide + gap) / this.cells[cellSize()])) : 1;
    const cell = (wide - gap * (columns - 1)) / columns;
    this.box.style.setProperty("--cell", cell + "px");
    const sample = this.make({ name: "A long name that needs two lines. ".repeat(4), size: 0, time: 0, id: "", path: "", kind: "other" }, this.grid);
    const head = this.heading({ title: "A", note: "1" });
    sample.classList.add("sample");
    this.box.append(sample, head);
    this.sizes = { row: Math.ceil(sample.offsetHeight), head: Math.ceil(head.offsetHeight), cell, gap, columns };
    sample.remove();
    head.remove();
  }

  heading(tile) {
    const h = make("h2", "group"), words = make("span", "", tile.title);
    h.append(words, make("small", "", tile.note || ""));
    return h;
  }

  // The first tile that ends below y.
  first(y) {
    let a = 0, b = this.tiles.length;
    while (a < b) { const m = (a + b) >> 1; if (this.tiles[m].top + this.tiles[m].height > y) b = m; else a = m + 1; }
    return a;
  }

  // What the person looks at stays where it is when files come or go above it.
  anchor() {
    if (!this.box.clientWidth || !this.tiles.length) return null;
    const above = -this.box.getBoundingClientRect().top;
    if (above <= 0) return null;
    const tile = this.tiles[this.first(above)];
    return tile && { key: tile.key, off: tile.top - above, e: tile.e, i: this.tiles.indexOf(tile), old: this.tiles };
  }

  hold({ key, off, i, old }) {
    const now = new Map(this.tiles.map(t => [t.key, t]));
    let tile = now.get(key);
    for (let k = i; !tile && k < old.length; k++) tile = now.get(old[k].key);        // it is gone: take the next one
    if (!tile) return;
    const box = scroller(this.box);
    box.scrollTop += tile.top - off + this.box.getBoundingClientRect().top;
  }

  // lead: how far below the top of the screen the entry ends up.
  scrollTo(key, lead = innerHeight / 3) {
    const tile = this.tiles.find(t => t.key === key), box = scroller(this.box);
    if (tile) box.scrollTop += this.box.getBoundingClientRect().top + tile.top - lead;
    this.draw();
    return this.live.get(key)?.el;
  }

  // The screen scrolls without waiting for the page. In a fast fling it is several rows further when these are drawn,
  // so the faster it moves, the more is drawn ahead. The pace fades slowly, because one fling often follows another.
  ahead(above) {
    const now = performance.now(), past = now - this.drawn.at;
    const pace = past > 0 && past < 400 ? (above - this.drawn.above) / past : 0, kept = this.drawn.pace * .92;     // pixels per ms
    this.drawn = { at: now, above, pace: Math.abs(pace) > Math.abs(kept) ? pace : kept };
    return Math.max(-4000, Math.min(4000, this.drawn.pace * 120));
  }

  draw() {
    if (!this.box.clientWidth) return;
    const above = -this.box.getBoundingClientRect().top, ahead = this.ahead(above), shown = new Set();
    const from = above - 700 + Math.min(0, ahead), to = above + innerHeight + 700 + Math.max(0, ahead);
    let last = null;
    for (let i = this.first(from); i < this.tiles.length && this.tiles[i].top < to; i++) {
      const tile = this.tiles[i], stamp = tile.e ? [tile.e.path, tile.e.size, tile.e.time, tile.e.count, tile.e.fav].join("|") : tile.title + tile.note;
      let now = this.live.get(tile.key);
      if (now && now.stamp !== stamp) { now.el.remove(); now = null; }
      if (!now) this.live.set(tile.key, now = { stamp, el: tile.e ? this.make(tile.e, this.grid) : this.heading(tile) });
      const el = now.el;
      el.style.top = tile.top + "px";
      el.style.left = tile.left + "px";
      if (tile.e && !this.grid) el.style.height = tile.height + "px";
      if (tile.e) {
        el.entry = tile.e;
        el.ariaPosInSet = tile.at + 1;
        el.ariaSetSize = this.count;
        this.paint(el, tile.e);
      }
      if (el.parentNode !== this.box || el.previousElementSibling !== last) last ? last.after(el) : this.box.prepend(el);      // screen readers follow this order
      last = el;
      shown.add(tile.key);
    }
    for (const [key, { el }] of this.live) if (!shown.has(key)) { el.remove(); this.live.delete(key); }
    if (Math.abs(this.drawn.pace) < 2) fetchPictures();
    else { clearTimeout(fetchTimer); fetchTimer = setTimeout(fetchPictures, 150); }     // rows that fly past need no pictures
  }

  clear() {
    for (const { el } of this.live.values()) el.remove();
    this.live.clear();
  }
}

// ---------------------------------------------------------------- pictures
// The square before a name: the symbol of the type, and over it the picture when there is one.
function square(e) {
  const box = tile(e.dir ? "folder" : kindOf(e.name));
  if (e.dir || !e.id || !e.size || !["photo", "video", "document"].includes(e.kind)) return box;
  const have = pictures.get(e.id);
  if (have) {
    hang(have, box);
    pictures.delete(e.id);
    pictures.set(e.id, have);
  } else if (!noPicture.has(e.id)) wanted.set(e.id, { box, since: 0 });
  return box;
}

// The same photo can be in two lists, Files and Photos, and an <img> only in one place: the second place gets a copy.
function hang(img, box) {
  if (!box.querySelector("img")) box.append(img.isConnected ? img.cloneNode() : img);
}

const pictures = new Map();         // id -> <img>, the last used at the end. The browser is not allowed to keep them itself.
const noPicture = new Set();
const wanted = new Map();           // id -> the square that waits for it, and since when it is on screen
let fetching = 0, fetchTimer = 0;

// Only for what is on screen and stays there for a moment: a missing picture can mean a download from Telegram.
function fetchPictures() {
  clearTimeout(fetchTimer);
  let later = false;
  for (const [id, w] of wanted) {
    if (!w.box.isConnected) { wanted.delete(id); continue; }
    const at = w.box.getBoundingClientRect(), now = performance.now();
    if (at.bottom < 0 || at.top > innerHeight) { w.since = 0; continue; }       // only drawn ahead: scrolling asks again
    w.since ||= now;
    if (now - w.since < 120) { later = true; continue; }
    if (fetching >= 4) return;                              // the page needs the other connections itself
    wanted.delete(id);
    fetchPicture(id, w.box);
  }
  if (later) fetchTimer = setTimeout(fetchPictures, 60);
}

function fetchPicture(id, box) {
  const img = new Image();
  img.alt = "";
  img.draggable = false;
  img.decoding = "async";
  img.dataset.id = id;
  fetching++;
  img.onload = () => {
    fetching--;
    pictures.set(id, img);
    noPicture.delete(id);
    if (pictures.size > 300) pictures.delete(pictures.keys().next().value);
    for (const one of new Set([box, ...squaresOf(id)])) if (one.isConnected) hang(img, one);
    fetchPictures();
  };
  img.onerror = () => {
    fetching--;
    noPicture.add(id);                                      // until view.js says that it is ready now
    thumbLater(id, () => { const now = squareOf(id); if (now) fetchPicture(id, now); else noPicture.delete(id); });
    fetchPictures();
  };
  img.src = "view/thumb/" + id;
}

function squaresOf(id) {
  return longLists.filter(list => list.live.has(id)).map(list => list.live.get(id).el.querySelector(".tile")).filter(Boolean);
}

// The one that is seen, not the one in the list of another tab.
function squareOf(id) {
  const all = squaresOf(id);
  return all.find(one => one.getClientRects().length) || all[0] || null;
}

function forgetPictures() {
  pictures.clear();
  wanted.clear();
  noPicture.clear();
}
