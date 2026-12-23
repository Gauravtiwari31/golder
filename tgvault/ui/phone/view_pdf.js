"use strict";
// PDF files. Media.java draws pages as pictures, here they are put below each other. Only pages near the screen have one,
// and when somebody zooms in, the part on the screen is drawn once more, sharp.

async function showPdf(entry, body, password = "") {
  let locked = false;
  const open = () => getView("pdf/" + entry.id, viewer.stop.signal, { "X-Password": encodeURIComponent(password) }).then(r => r.json());
  viewer.leave = () => quiet("close_file");
  const pages = await loading(body, entry, open, { handle: e => (locked = e.status === 401), again: () => showPdf(entry, body, password) });
  if (locked && viewer.entry === entry) return askPassword(entry, body, !!password);
  if (!pages) return;
  if (!pages.length) return failed(body, entry, new ViewError(415, "There are no pages in this file."));
  const at = await placeOf(entry);
  if (viewer.entry === entry) new PdfPages(entry, body, pages, open, at || 1);
}

function askPassword(entry, body, wrong) {
  const box = make("form", "view-fail pdf-lock"), empty = emptyState("lock", "Protected with a password", wrong ? "That password is not right. Try again." : "Enter the password of this PDF. Golder does not store it.");
  const input = make("input"), go = make("button", "primary", "Open");
  empty.querySelector(".tile").dataset.kind = "pdf";
  Object.assign(input, { type: "password", autocomplete: "off", ariaLabel: "Password of this PDF", enterKeyHint: "go" });
  box.append(empty, input, go);
  box.addEventListener("submit", ev => { ev.preventDefault(); if (input.value) { box.remove(); showPdf(entry, body, input.value); } });
  body.append(box);
  input.focus();
}

class PdfPages {
  constructor(entry, body, pages, reopen, at) {
    Object.assign(this, { entry, pages, reopen, zoom: 1, live: new Map(), stop: viewer.stop.signal, busy: 0 });
    this.box = make("div", "pdf");
    this.box.tabIndex = 0;
    this.inside = make("div", "pdf-in");
    this.box.append(this.inside);
    this.grip = make("button", "pdf-grip");                         // shows the page, scrolls when it is pulled, asks when it is tapped
    body.append(this.box, this.grip);
    this.off = new AbortController();
    const on = (el, type, run, passive = true) => el.addEventListener(type, run, { signal: this.off.signal, passive });
    let asked = 0;
    on(this.box, "scroll", () => { asked ||= requestAnimationFrame(() => { asked = 0; this.draw(); }); });
    on(this.box, "touchstart", ev => this.down(ev), false);
    on(this.box, "touchmove", ev => this.move(ev), false);
    on(this.box, "touchend", ev => this.up(ev), false);
    on(this.box, "touchcancel", ev => this.up(ev), false);
    on(this.grip, "pointerdown", ev => this.pull(ev));
    on(this.grip, "click", () => this.ask());
    const seen = new ResizeObserver(() => {
      if (!this.box.clientWidth || this.box.clientWidth === this.wide && this.box.clientHeight === this.tall) return;
      const page = this.now;
      this.layout();
      this.go(page ?? at);
    });
    seen.observe(this.box);
    viewer.leave = () => {
      this.off.abort();
      seen.disconnect();
      this.motion?.stop();
      clearTimeout(this.later);
      for (const i of [...this.live.keys()]) this.drop(i);
      if (pages.length > 9) quiet("place", { id: entry.id, at: this.now, length: 1e9 });
      quiet("close_file");
    };
    viewer.facts = [["Pages", pages.length.toLocaleString("en")]];
  }

  // Everything is as large as at zoom 1 times the zoom, so that a point of the paper is easy to find again.
  layout() {
    this.wide = this.box.clientWidth;
    this.tall = this.box.clientHeight;
    this.unit = Math.min(this.wide, 1000) / Math.max(...this.pages.map(p => p[0]));
    this.tops = [];
    let top = 0;
    for (const [, h] of this.pages) { this.tops.push(top); top += h * this.unit + 8; }
    this.height = top - 8;
    this.end = parseFloat(getComputedStyle(this.box).getPropertyValue("--bottom")) || 0;      // the last page ends above the gesture bar
    for (const i of [...this.live.keys()]) this.drop(i);
    this.place();
  }

  place() {
    const z = this.zoom, most = Math.min(this.wide, 1000) * z;
    this.left = Math.max(0, (this.wide - most) / 2);
    this.inside.style.width = Math.max(this.wide, most) + "px";
    this.inside.style.height = this.height * z + this.end + "px";
    for (const [i, p] of this.live) this.putPage(i, p);
  }

  putPage(i, p) {
    const [w, h] = this.pages[i], u = this.unit * this.zoom, most = Math.min(this.wide, 1000) * this.zoom;
    Object.assign(p.el.style, { width: w * u + "px", height: h * u + "px", transform: `translate(${this.left + (most - w * u) / 2}px, ${this.tops[i] * this.zoom}px)` });
    if (p.part) { p.part.remove(); p.part = p.shown = null; }
  }

  go(page) {
    this.box.scrollTop = this.tops[Math.min(this.pages.length, Math.max(1, Math.round(page))) - 1] * this.zoom;
    this.draw();
  }

  pageAt(y) {                                                       // the last page that starts above y
    let a = 0, b = this.tops.length - 1;
    while (a < b) { const m = (a + b + 1) >> 1; if (this.tops[m] * this.zoom <= y) a = m; else b = m - 1; }
    return a;
  }

  draw() {
    if (!this.tops) return;
    const y = this.box.scrollTop, tall = this.tall;
    const first = this.pageAt(y - tall), last = this.pageAt(y + tall * 2), now = this.pageAt(y + tall / 2) + 1;
    for (const i of [...this.live.keys()]) if (i < first || i > last) this.drop(i);
    for (let i = first; i <= last; i++) {
      if (this.live.has(i)) continue;
      const p = { el: make("div", "pdf-page") };
      p.el.role = "img";
      p.el.ariaLabel = `Page ${i + 1}`;
      this.live.set(i, p);
      this.putPage(i, p);
      this.inside.append(p.el);
    }
    if (now !== this.now) {
      this.now = now;
      text(this.grip, `${now.toLocaleString("en")} / ${this.pages.length.toLocaleString("en")}`);
      this.grip.ariaLabel = `Page ${now} of ${this.pages.length}. Go to a page`;
    }
    const room = this.inside.offsetHeight - tall, high = this.grip.offsetHeight;
    this.grip.style.transform = `translateY(${room > 0 ? 8 + y / room * (tall - high - 16 - this.end) : 8}px)`;
    this.grip.classList.add("on");
    clearTimeout(this.fade);
    this.fade = setTimeout(() => { if (!this.pulling) this.grip.classList.remove("on"); }, 1600);
    clearTimeout(this.later);                                       // pages that fly past are not drawn
    this.later = setTimeout(() => this.next(), 90);
  }

  drop(i) {
    const p = this.live.get(i);
    this.live.delete(i);
    if (p.url) URL.revokeObjectURL(p.url);
    p.el.remove();
  }

  // Draws one picture after the other: first the pages on the screen, then what is zoomed in, then the pages around.
  async next() {
    if (this.busy || this.stop.aborted || this.held) return;
    const y = this.box.scrollTop, on = i => this.tops[i] * this.zoom < y + this.tall && (this.tops[i] + this.pages[i][1] * this.unit) * this.zoom > y;
    const waiting = [...this.live.keys()].filter(i => !this.live.get(i).img && !this.live.get(i).bad), seen = waiting.filter(on);
    let job = null;
    if (seen.length) job = () => this.whole(Math.min(...seen));
    else {
      const part = this.zoom > 1.05 ? [...this.live.keys()].filter(on).map(i => this.partOf(i)).find(Boolean) : null;
      if (part) job = () => this.sharp(part);
      else if (waiting.length) job = () => this.whole(waiting.sort((a, b) => Math.abs(a + 1 - this.now) - Math.abs(b + 1 - this.now))[0]);
    }
    if (!job) return;
    this.busy = 1;
    try { await job(); } catch (e) { if (!this.stop.aborted) console.error(e); }
    this.busy = 0;
    this.next();
  }

  async picture(query) {
    const path = `pdf/${this.entry.id}?${new URLSearchParams(query)}`;
    let r;
    try { r = await getView(path, this.stop); } catch (e) {
      if (e.status !== 409) throw e;
      await this.reopen();                                          // the app was started again in the meantime
      r = await getView(path, this.stop);
    }
    const url = URL.createObjectURL(await r.blob()), img = new Image();
    img.alt = "";
    img.src = url;
    await img.decode();
    return [url, img];
  }

  async whole(i) {
    const p = this.live.get(i), [w, h] = this.pages[i];
    const scale = Math.min(this.unit * Math.min(devicePixelRatio, 3), 4000 / Math.max(w, h));
    try {
      const [url, img] = await this.picture({ page: i, scale, x: 0, y: 0, w: Math.max(1, Math.floor(w * scale)), h: Math.max(1, Math.floor(h * scale)) });
      if (this.live.get(i) !== p) return URL.revokeObjectURL(url);
      Object.assign(p, { url, img });
      p.el.prepend(img);
    } catch (e) {
      p.bad = true;
      if (this.stop.aborted) return;
      p.el.append(make("span", "", e instanceof ViewError ? e.message : "This page cannot be shown."));
    }
  }

  // The part of page i that is on the screen, with some space around it. Null when it is there already.
  partOf(i) {
    const p = this.live.get(i), z = this.zoom, u = this.unit * z, dpr = Math.min(devicePixelRatio, 3), scale = u * dpr, [pw, ph] = this.pages[i].map(v => v * u);
    if (!p.img || p.bad) return null;
    const left = this.box.scrollLeft - this.left - (Math.min(this.wide, 1000) * z - pw) / 2, top = this.box.scrollTop - this.tops[i] * z;
    const x0 = Math.max(0, left), y0 = Math.max(0, top), x1 = Math.min(pw, left + this.wide), y1 = Math.min(ph, top + this.tall), s = p.shown;
    if (x1 - x0 < 2 || y1 - y0 < 2 || s && s.z === z && s.x <= x0 + 1 && s.y <= y0 + 1 && s.x + s.w >= x1 - 1 && s.y + s.h >= y1 - 1) return null;
    const mx = this.wide * .2, my = this.tall * .2, x = Math.max(0, x0 - mx), y = Math.max(0, y0 - my);
    return { i, p, z, scale, x, y, w: Math.min(pw, x1 + mx) - x, h: Math.min(ph, y1 + my) - y, dpr };
  }

  async sharp(t) {
    const [url, img] = await this.picture({ page: t.i, scale: t.scale, x: Math.round(t.x * t.dpr), y: Math.round(t.y * t.dpr), w: Math.round(t.w * t.dpr), h: Math.round(t.h * t.dpr) })
      .catch(e => { t.p.shown = t; throw e; });
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    if (this.live.get(t.i) !== t.p || this.zoom !== t.z) return;
    Object.assign(img.style, { left: t.x + "px", top: t.y + "px", width: t.w + "px", height: t.h + "px" });
    t.p.el.append(img);
    t.p.part?.remove();
    Object.assign(t.p, { part: img, shown: t });
  }

  // -------------------------------------------------------------- two fingers, two taps
  spot(ev) {
    const r = this.box.getBoundingClientRect(), t = [...ev.touches].slice(0, 2);
    return { x: t.reduce((n, p) => n + p.clientX, 0) / t.length - r.left, y: t.reduce((n, p) => n + p.clientY, 0) / t.length - r.top,
      gap: t[1] ? Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY) : 0 };
  }

  hold(x, y) {                                                      // the point of the paper that stays under the fingers
    this.motion?.stop();
    if (this.held) this.commit();
    this.held = { x, y, px: this.box.scrollLeft + x, py: this.box.scrollTop + y, sx: this.box.scrollLeft, sy: this.box.scrollTop, k: 1 };
    this.inside.style.willChange = "transform";
  }

  stretch(k, x, y) {
    const h = this.held;
    Object.assign(h, { k, x, y });
    this.inside.style.transform = `translate(${x + h.sx - k * h.px}px, ${y + h.sy - k * h.py}px) scale(${k})`;
  }

  commit() {
    const { k, x, y, px, py } = this.held, left = this.left;
    this.held = null;
    this.zoom = Math.max(1, Math.min(8, this.zoom * k));
    this.inside.style.transform = this.inside.style.willChange = "";
    this.place();
    this.box.scrollLeft = this.left + (px - left) * k - x;
    this.box.scrollTop = py * k - y;
    this.draw();
  }

  zoomTo(zoom) {                                                    // from where the paper is held now
    const h = this.held, to = zoom / this.zoom, { x, y } = h;
    this.motion = spring([h.k * 1000], [to * 1000], [0], ([v]) => { if (this.held) this.stretch(v / 1000, x, y); }, () => { if (this.held) this.commit(); }, 18);
  }

  down(ev) {
    if (ev.touches.length === 2) {
      ev.preventDefault();
      this.tapAt = this.lastTap = null;
      const s = this.spot(ev);
      this.hold(s.x, s.y);
      this.gap = s.gap;
    } else if (ev.touches.length === 1) {
      if (this.held) { this.motion?.stop(); this.commit(); }
      const s = this.spot(ev);
      this.tapAt = [ev.timeStamp, s.x, s.y];
    }
  }

  move(ev) {
    if (this.held && ev.touches.length === 2) {
      if (ev.cancelable) ev.preventDefault();
      const s = this.spot(ev), z = this.zoom * s.gap / this.gap;
      this.stretch((z < 1 ? 1 - (1 - z) * .4 : z > 8 ? 8 * (z / 8) ** .3 : z) / this.zoom, s.x, s.y);
    } else if (this.tapAt) {
      const s = this.spot(ev);
      if (Math.hypot(s.x - this.tapAt[1], s.y - this.tapAt[2]) > 10) this.tapAt = null;
    }
  }

  up(ev) {
    if (this.held && ev.touches.length < 2) {
      const z = this.zoom * this.held.k;
      if (z < 1 || z > 8) this.zoomTo(Math.max(1, Math.min(8, z))); else this.commit();
      this.tapAt = null;
      return;
    }
    if (!this.tapAt || ev.type === "touchcancel" || ev.timeStamp - this.tapAt[0] > 300) { this.lastTap = null; return; }
    const [, x, y] = this.tapAt, last = this.lastTap;
    if (last && ev.timeStamp - last[0] < 320 && Math.hypot(x - last[1], y - last[2]) < 40) {
      ev.preventDefault();
      this.lastTap = null;
      this.hold(x, y);
      this.zoomTo(this.zoom > 1.05 ? 1 : 2.5);
    } else this.lastTap = [ev.timeStamp, x, y];
  }

  // -------------------------------------------------------------- going far
  pull(ev) {
    const start = ev.clientY, from = this.box.scrollTop, room = this.inside.offsetHeight - this.tall, way = this.tall - this.grip.offsetHeight - 16 - this.end;
    this.grip.setPointerCapture(ev.pointerId);
    const off = new AbortController();
    this.pulled = false;
    this.grip.addEventListener("pointermove", m => {
      if (Math.abs(m.clientY - start) > 6) this.pulling = this.pulled = true;
      if (this.pulling) this.box.scrollTop = from + (m.clientY - start) / way * room;
    }, { signal: off.signal });
    for (const type of ["pointerup", "pointercancel"]) this.grip.addEventListener(type, () => { off.abort(); this.pulling = false; this.draw(); }, { signal: off.signal });
  }

  async ask() {
    if (this.pulled) { this.pulled = false; return; }
    const input = $("name-input"), yes = $("name-ask").querySelector(".primary"), save = yes.textContent;
    input.inputMode = "numeric";
    text(yes, "Go");
    const page = parseInt(await askName(`Go to page (1 to ${this.pages.length})`, String(this.now)), 10);
    input.inputMode = "";
    text(yes, save);
    if (page && this.box.isConnected) this.go(page);
  }
}
