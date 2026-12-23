"use strict";
// Opens files inside the app. Here: the frame every viewer uses, photos and audio. Videos are played by PlayerActivity.
// PDF files and documents are in view_pdf.js and view_docs.js, which are loaded when the first one is opened.

// ---------------------------------------------------------------- thumbnails
// view/thumb/<id> never waits for a download. When a missing picture is ready, its id appears in state.thumbs.
const thumbWaits = new Map();
function thumbLater(id, run) { thumbWaits.set(id, run); }

const renderBeforeView = render;
render = function (s) {
  renderBeforeView(s);
  if (s.stage !== "ready" && viewer.entry) closeView(true);         // logged out
  for (const id of thumbWaits.size ? s.thumbs || [] : []) {
    const run = thumbWaits.get(id);
    thumbWaits.delete(id);
    run?.();
  }
};

// ---------------------------------------------------------------- the frame
const viewer = { entry: null, entries: [], square: null, stop: null, leave: null, facts: [] };
const NOT_HERE = new Set("raw tif tiff wma mid midi doc odt rtf pages epub ppt odp key ods rar 7z tar gz bz2 xz tgz iso".split(" "));
const viewScripts = new Map();

function canView(name) { return kindOf(name) !== "file" && !NOT_HERE.has(name.split(".").pop().toLowerCase()); }

// entries: the list around it, for the next and the previous one. square: the tile that was tapped.
function openFile(entry, entries = [entry], square = null) {
  if (!canView(entry.name) || !entry.id) return false;
  const kind = kindOf(entry.name);
  if (kind === "video") playVideo(entry, entries); else startView(entry, entries, square, kind);
  return true;
}

function startView(entry, entries, square, kind) {
  if (viewer.entry) cleanView();
  Object.assign(viewer, { entry, entries, square, stop: new AbortController(), leave: null, facts: [] });
  const box = $("view"), body = $("view-body");
  box.dataset.kind = kind;
  box.classList.remove("bare");
  nameView(entry);
  $("view-tools").replaceChildren();
  body.replaceChildren();
  growFrom(square, () => {
    box.hidden = false;
    setMode("view");
    for (const el of document.body.children) if (el !== box && !el.matches("dialog, #toast, script")) el.inert = true;
    box.focus({ preventScroll: true });
    if (kind === "photo") viewer.leave = new PhotoStage(entry, entries, body).leave;
    else if (kind === "audio") showAudio(entry, entries, body);
    else {
      const wait = make("div", "view-wait");
      body.append(wait);
      loadScript(kind === "pdf" ? "view_pdf" : "view_docs").then(() => {
        wait.remove();
        if (viewer.entry === entry) (kind === "pdf" ? showPdf : showDocument)(entry, body);
      }, () => failed(body, entry, new ViewError(0, GONE)));
    }
    return box;
  });
}

function nameView(entry, note = "") {
  viewer.entry = entry;
  text($("view-name"), entry.name);
  text($("view-note"), note);
}

// plain: without movement. Where a finger pulled a photo to is where it starts from.
async function closeView(plain) {
  const { entry, square } = viewer;
  if (!entry) return;
  viewer.entry = null;
  viewer.stop.abort();
  setMode("");
  for (const el of document.body.children) el.inert = false;
  const end = () => { if (!viewer.entry) { cleanView(); $("view").hidden = true; } };
  if (plain) return end();
  await shrinkTo(squareOf(entry.id) || (square?.isConnected ? square : null), end);
}

function cleanView() {
  viewer.stop?.abort();
  viewer.leave?.();
  viewer.leave = null;
  $("view").style.removeProperty("--dim");
  $("view-bar").style.opacity = "";
  $("view-body").replaceChildren();
}

function loadScript(name) {
  if (!viewScripts.has(name)) {
    viewScripts.set(name, new Promise((done, not) => {
      const s = make("script");
      s.src = `phone/${name}.js`;
      s.onload = done;
      s.onerror = () => { viewScripts.delete(name); s.remove(); not(); };
      document.head.append(s);
    }));
  }
  return viewScripts.get(name);
}

backSteps.unshift(only => {
  if (!viewer.entry) return false;
  if (!only) closeView();
  return true;
});
$("view-back").addEventListener("click", () => closeView());

// A button in the bar for the viewer that is open.
function viewTool(picture, label, run) {
  const b = make("button", "icon");
  b.ariaLabel = label;
  b.append(icon(picture));
  b.addEventListener("click", () => run(b));
  $("view-tools").append(b);
  return b;
}

// ---------------------------------------------------------------- what can be done with the file
$("view-more").addEventListener("click", () => {
  const e = viewer.entry, sheet = $("view-menu"), row = (picture, label, run, note) => choiceRow({ icon: picture, label, run, note }, sheet);
  if (!e) return;
  text($("view-menu-name"), e.name);
  const rows = [
    row("download", "Save to phone", () => fetchFiles([e], "down"), "In Download/Golder"),
    row("share", "Share", () => fetchFiles([e], "share")),
    row("open-in", "Open with another app", () => openElsewhere(e)),
    row("info", "Details", () => showInfo(e)),
    row(e.fav ? "star-fill" : "star", e.fav ? "Remove from favourites" : "Add to favourites", () => setFavourite([e], !e.fav)),
    row("trash", "Delete", async () => { if (await removeFiles([e]) === true) closeView(); }),
  ];
  rows.at(-1).classList.add("danger");
  $("view-menu-list").replaceChildren(...rows);
  openSheet(sheet);
});

function openElsewhere(e) { post("fetch", { path: e.path, kind: "open" }); }

function showInfo(e) {
  const list = [["Name", e.name], ["Size", size(e.size)], ["Added", e.time ? new Date(e.time * 1000).toLocaleString([], { dateStyle: "long", timeStyle: "short" }) : ""],
    ...viewer.facts, ["Folder", folderOf(e)]];
  $("view-info-list").replaceChildren(...list.filter(x => x[1]).flatMap(([name, value]) => [make("dt", "", name), make("dd", "", value)]));
  openSheet($("view-info"));
}

// ---------------------------------------------------------------- loading
class ViewError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function getView(path, signal, headers) {
  let r;
  try {
    r = await fetch("view/" + path, { signal, headers });
  } catch (e) {
    throw signal?.aborted ? e : new ViewError(0, GONE);
  }
  if (!r.ok) throw new ViewError(r.status, await r.text());
  return r;
}

// Where somebody stopped the last time: seconds, or a page. 0 at the start.
const placeOf = entry => getView("load/" + entry.id, viewer.stop.signal).then(r => r.json()).then(r => r.at, () => 0);

// Runs `work` and shows in `box` how far the download is. Answers null when it failed or the viewer was closed.
async function loading(box, entry, work, { low = false, signal = viewer.stop.signal, again, handle } = {}) {
  const wait = make("div", "view-wait" + (low ? " low" : ""));
  let tell;                                                         // (part of 1, words)
  if (low) {
    const pill = make("div", "pill"), bar = make("progress"), note = make("small", "", "Loading");
    note.role = "status";
    pill.append(bar, note);
    wait.append(pill);
    tell = (part, words) => { bar.value = part; text(note, words); };
  } else {
    const mark = loadingMark("Opening the file"), no = make("button", "plain", "Cancel");
    no.addEventListener("click", () => closeView());
    wait.append(mark, no);
    tell = (part, words) => { mark.show(part); mark.say(words); };
  }
  const start = setTimeout(() => box.append(wait), 300);
  const poll = setInterval(async () => {
    try {
      const p = await (await getView("load/" + entry.id, signal)).json();
      if (p.of) tell(p.done / p.of, `${size(p.done)} of ${size(p.of)}`);
    } catch { /* the work itself reports what is wrong */ }
  }, 600);
  try {
    return await work();
  } catch (e) {
    if (!signal.aborted && !handle?.(e)) failed(box, entry, e, again || (() => loading(box, entry, work, { low, signal, again, handle })));
    return null;
  } finally {
    clearTimeout(start);
    clearInterval(poll);
    wait.remove();
  }
}

function failed(box, entry, error, again) {
  const fail = make("div", "view-fail"), later = [0, 499, 502, 503].includes(error.status) && again;
  const note = error instanceof ViewError ? error.message : "Something went wrong with this file.";
  if (!(error instanceof ViewError)) console.error(error);
  fail.append(later ? emptyState(kindOf(entry.name), "Not loaded", note, "Try again", () => { fail.remove(); again(); })
    : error.status === 404 ? emptyState("file", "Not here any more", note)
    : emptyState(kindOf(entry.name), "Cannot be shown here", note, "Open with another app", () => openElsewhere(entry)));
  box.append(fail);
}

// ---------------------------------------------------------------- springs
// Moves numbers to their targets like a spring that does not swing. It starts at the speed of the finger (per ms) and can
// be stopped at any point. put(values) draws them.
function spring(from, to, speed, put, done, stiff = 20) {
  let stopped = false, first = 0;
  const w = stiff / 1000, away = from.map((v, i) => v - to[i]), push = away.map((d, i) => (speed[i] || 0) + w * d);
  const step = now => {
    if (stopped) return;
    first ||= now - 8;
    const t = now - first, fade = Math.exp(-w * t), left = away.map((d, i) => (d + push[i] * t) * fade);
    if (calm.matches || t > 1200 || (t > 60 && left.every((d, i) => Math.abs(d) < Math.max(.002, Math.abs(to[i]) * .0005, i < 2 ? .3 : 0)))) {
      put(to);
      return done?.();
    }
    put(left.map((d, i) => to[i] + d));
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
  return { stop() { stopped = true; } };
}

const within = (v, most) => Math.max(-most, Math.min(most, v));
const resisting = (v, most) => Math.abs(v) <= most ? v : Math.sign(v) * (most + (Math.abs(v) - most) * .38);

// The speed of a finger in its last moments: [[time, x, y], ...] -> [x, y] per ms
function speedOf(track, now) {
  const [a, b] = [track[0], track.at(-1)];
  return !a || now - b[0] > 60 || b[0] === a[0] ? [0, 0] : [(b[1] - a[1]) / (b[0] - a[0]), (b[2] - a[2]) / (b[0] - a[0])];
}

// ---------------------------------------------------------------- photos
// Three slides are in the page: the photo, the one before and the one after it. `pull` is how far the finger has moved them.
class PhotoStage {
  constructor(entry, entries, body) {
    this.list = entries.filter(e => ["photo", "video"].includes(kindOf(e.name)) && canView(e.name));
    this.at = Math.max(0, this.list.indexOf(entry));
    if (!this.list.includes(entry)) this.list = [entry];
    this.slides = new Map();
    this.pull = 0;
    this.points = new Map();
    this.track = [];
    this.box = make("div", "stage");
    this.row = make("div", "slides");
    this.box.append(this.row);
    for (const [label, way] of [["Previous", -1], ["Next", 1]]) {   // for screen readers
      const b = make("button", "unseen", label);
      b.addEventListener("click", () => this.turn(way));
      this.box.append(b);
    }
    body.append(this.box);
    this.off = new AbortController();
    const on = (el, type, run) => el.addEventListener(type, run, { signal: this.off.signal });
    on(this.box, "pointerdown", ev => this.down(ev));
    on(this.box, "pointermove", ev => this.move(ev));
    on(this.box, "pointerup", ev => this.up(ev));
    on(this.box, "pointercancel", ev => this.up(ev));
    on(window, "resize", () => this.fitAll());
    this.leave = () => {
      this.off.abort();
      this.motion?.stop();
      clearTimeout(this.tapped);
      for (const i of [...this.slides.keys()]) this.drop(i);
      quiet("screen", { black: false });
    };
    quiet("screen", { black: true });
    this.show();
  }

  get now() { return this.slides.get(this.at); }

  // Makes the slides around the current one and forgets the others.
  show() {
    for (const i of [...this.slides.keys()]) if (Math.abs(i - this.at) > 1) this.drop(i);
    for (const i of [this.at, this.at + 1, this.at - 1]) if (this.list[i] && !this.slides.has(i)) this.add(i);
    for (const [i, s] of this.slides) {
      s.el.style.left = (i - this.at) * (innerWidth + 16) + "px";
      s.pic.toggleAttribute("data-hero", i === this.at);
      s.el.inert = i !== this.at;
    }
    nameView(this.list[this.at], this.list.length > 1 ? `${(this.at + 1).toLocaleString("en")} of ${this.list.length.toLocaleString("en")}` : "");
    viewer.facts = this.now.facts;
    this.load(this.now).then(() => {                                // the neighbours wait until this one is there
      for (const i of [this.at + 1, this.at - 1]) {
        const s = this.slides.get(i);
        if (s && s.entry.size < 16 * 1024 * 1024 && !this.off.signal.aborted) this.load(s);
      }
    });
  }

  add(i) {
    const entry = this.list[i], el = make("div", "slide"), pic = make("div", "pic"), video = kindOf(entry.name) === "video";
    const s = { entry, el, pic, video, w: 0, h: 0, x: 0, y: 0, s: 1, facts: [], stop: new AbortController() };
    this.slides.set(i, s);
    el.append(pic);
    const small = pictures.get(entry.id);
    if (small?.naturalWidth) this.thumb(s, small);
    else {
      const sign = tile(kindOf(entry.name)), img = new Image();
      el.append(sign);
      img.onload = () => { sign.remove(); if (!s.full && !s.w) this.thumb(s, img); };
      img.src = "view/thumb/" + entry.id;
      s.sign = sign;
    }
    if (video) {
      const b = make("button", "playit");
      b.ariaLabel = "Play " + entry.name;
      b.append(icon("play"));
      b.addEventListener("click", () => playVideo(entry, this.list));
      el.append(b);
    }
    this.row.append(el);
  }

  thumb(s, img) {
    const c = make("canvas");
    c.width = img.naturalWidth;
    c.height = img.naturalHeight;
    c.getContext("2d").drawImage(img, 0, 0);
    s.pic.prepend(c);
    this.fit(s, c.width, c.height);
  }

  drop(i) {
    const s = this.slides.get(i);
    this.slides.delete(i);
    s.stop.abort();
    if (s.url) URL.revokeObjectURL(s.url);
    s.el.remove();
  }

  load(s) {
    if (s.video) return Promise.resolve();
    return s.loading ||= loading(s.el, s.entry, async () => {
      const r = await getView("photo/" + s.entry.id, s.stop.signal), [w, h] = (r.headers.get("X-Size") || "").split(" ");
      s.url = URL.createObjectURL(await r.blob());
      const img = new Image();
      img.alt = s.entry.name;
      img.draggable = false;
      img.src = s.url;
      try {
        await img.decode();
      } catch {
        throw new ViewError(415, "This picture is damaged or in a format this phone does not know.");
      }
      s.full = true;
      s.sign?.remove();
      if (+w) s.facts.push(["Dimensions", `${w} × ${h} pixels`]);
      s.pic.append(img);
      this.fit(s, img.naturalWidth || 512, img.naturalHeight || 512, +w);    // an SVG may have no size
    }, { low: true, signal: s.stop.signal, again: () => { s.loading = null; this.load(s); } });
  }

  fit(s, w, h, real) {
    const scale = Math.min(innerWidth / w, innerHeight / h, s.full && !/\.svg$/i.test(s.entry.name) ? 3 : Infinity);
    Object.assign(s, { pw: w, ph: h, w: w * scale, h: h * scale });
    s.most = Math.max(4, Math.min(12, (real || w) / s.w * 2));
    s.pic.style.width = s.w + "px";
    s.pic.style.height = s.h + "px";
    s.pic.style.margin = `${-s.h / 2}px 0 0 ${-s.w / 2}px`;
  }

  fitAll() {
    this.motion?.stop();
    this.pull = 0;
    for (const [i, s] of this.slides) {
      if (s.pw) this.fit(s, s.pw, s.ph);
      s.el.style.left = (i - this.at) * (innerWidth + 16) + "px";
      this.put(s, 0, 0, 1);
    }
    this.slide(0);
    this.rest();
  }

  put(s, x, y, scale) {
    Object.assign(s, { x, y, s: scale });
    s.pic.style.transform = scale === 1 && !x && !y ? "" : `translate(${x}px, ${y}px) scale(${scale})`;
  }

  slide(pull) {
    this.pull = pull;
    this.row.style.transform = pull ? `translateX(${pull}px)` : "";
  }

  // While something moves it is drawn once and only shifted; at rest it is drawn sharp again.
  moving() { this.row.style.willChange = this.now.pic.style.willChange = "transform"; }
  rest() { this.row.style.willChange = ""; for (const s of this.slides.values()) s.pic.style.willChange = ""; }

  bounds(s, scale = s.s) { return [Math.max(0, (s.w * scale - innerWidth) / 2), Math.max(0, (s.h * scale - innerHeight) / 2)]; }

  // -------------------------------------------------------------- fingers
  down(ev) {
    if (ev.target.closest("button") || ev.button || !viewer.entry) return;
    this.motion?.stop();
    if (this.points.size === 2) return;
    this.box.setPointerCapture(ev.pointerId);
    this.points.set(ev.pointerId, [ev.clientX, ev.clientY]);
    if (this.points.size === 1) {
      this.kind = this.pull ? "page" : "";
      this.since = ev.timeStamp;
      this.still = !this.pull;
    } else {
      this.kind = "pinch";
      this.still = false;
      clearTimeout(this.tapped);
      if (this.pull) this.slide(0);
    }
    this.begin(ev);
  }

  begin(ev) {
    const s = this.now, p = [...this.points.values()];
    this.from = { x: s.x, y: s.y, s: s.s, pull: this.pull, at: this.middle(p), gap: p[1] ? Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1]) : 0 };
    this.track = [[ev.timeStamp, ...this.from.at]];
  }

  middle(p) { return p[1] ? [(p[0][0] + p[1][0]) / 2, (p[0][1] + p[1][1]) / 2] : p[0]; }

  move(ev) {
    if (!this.points.has(ev.pointerId)) return;
    this.points.set(ev.pointerId, [ev.clientX, ev.clientY]);
    const s = this.now, f = this.from, p = [...this.points.values()], at = this.middle(p);
    let dx = at[0] - f.at[0], dy = at[1] - f.at[1];
    this.track = [...this.track.filter(t => ev.timeStamp - t[0] < 90), [ev.timeStamp, ...at]];
    if (!this.kind) {
      if (Math.hypot(dx, dy) < 8) return;
      this.still = false;
      const [mx] = this.bounds(s), side = Math.abs(dx) > Math.abs(dy);
      if (s.s > 1.01) this.kind = side && (dx > 0 ? s.x >= mx - 1 : s.x <= 1 - mx) ? "page" : "pan";
      else this.kind = side ? "page" : dy > 0 ? "close" : "none";
      this.begin(ev);                                               // from here, so that nothing jumps
      [dx, dy] = [0, 0];
    }
    this.moving();
    if (this.kind === "page") {
      const pull = f.pull + dx, end = pull > 0 ? this.at === 0 : this.at === this.list.length - 1;
      this.slide(end ? pull * .35 : pull);
    } else if (this.kind === "pan") {
      const [mx, my] = this.bounds(s);
      this.put(s, resisting(f.x + dx, mx), resisting(f.y + dy, my), s.s);
    } else if (this.kind === "pinch") {
      let scale = f.s * Math.hypot(p[0][0] - p[1][0], p[0][1] - p[1][1]) / f.gap;
      scale = scale < 1 ? 1 - (1 - scale) * .5 : scale > s.most ? s.most * (scale / s.most) ** .3 : scale;
      const k = scale / f.s, cx = innerWidth / 2, cy = innerHeight / 2;      // the spot between the fingers stays between them
      this.put(s, at[0] - cx - (f.at[0] - cx - f.x) * k, at[1] - cy - (f.at[1] - cy - f.y) * k, scale);
    } else if (this.kind === "close") {
      this.put(s, dx, Math.max(dy, dy * .3), 1 - Math.min(.3, Math.max(0, dy) / innerHeight * .5));
      $("view").style.setProperty("--dim", Math.max(0, 1 - Math.max(0, dy) / innerHeight * 1.6));
      $("view-bar").style.opacity = dy > 20 ? 0 : "";
    }
  }

  up(ev) {
    if (!this.points.delete(ev.pointerId)) return;
    const s = this.now;
    if (this.points.size) {                                         // one finger of two is still there
      this.kind = s.s > 1 ? "pan" : "none";
      return this.begin(ev);
    }
    const [vx, vy] = speedOf(this.track, ev.timeStamp), cancelled = ev.type === "pointercancel";
    if (this.still && !cancelled && ev.timeStamp - this.since < 350) return this.tap(ev);
    if (this.kind === "page") {
      const goal = this.pull + vx * 200, half = innerWidth / 2;
      this.turn(cancelled ? 0 : goal < -half ? 1 : goal > half ? -1 : 0, vx);
    } else if (this.kind === "close" && !cancelled && s.y + vy * 200 > innerHeight * .22) {
      closeView();
    } else {
      $("view-bar").style.opacity = "";
      const scale = Math.max(1, Math.min(s.most, s.s)), [mx, my] = this.bounds(s, scale), pan = this.kind === "pan" && scale === s.s;
      const k = scale / s.s, dim = +($("view").style.getPropertyValue("--dim") || 1);
      this.settle(s, within(pan ? s.x + vx * 260 : s.x * k, mx), within(pan ? s.y + vy * 260 : s.y * k, my), scale,
        pan || this.kind === "close" ? [vx, vy] : [0, 0], pan ? 11 : 20, dim);
    }
  }

  settle(s, x, y, scale, speed, stiff, dim = 1) {
    this.moving();
    this.motion = spring([s.x, s.y, s.s, dim], [x, y, scale, 1], speed, v => {
      this.put(s, v[0], v[1], v[2]);
      if (dim < 1) $("view").style.setProperty("--dim", v[3]);
    }, () => this.rest(), stiff);
  }

  // The new photo is the current one at once; what still moves is only the picture of it.
  turn(way, speed = 0) {
    this.motion?.stop();
    if (this.list[this.at + way] && way) {
      const old = this.now;
      this.at += way;
      this.slide(this.pull + way * (innerWidth + 16));
      this.show();
      this.after = () => this.put(old, 0, 0, 1);                    // it is off the screen by then
    }
    this.moving();
    this.motion = spring([this.pull], [0], [speed], v => this.slide(v[0]), () => { this.after?.(); this.after = null; this.rest(); });
  }

  tap(ev) {
    const s = this.now, last = this.lastTap;
    clearTimeout(this.tapped);
    if (last && ev.timeStamp - last[0] < 300 && Math.hypot(ev.clientX - last[1], ev.clientY - last[2]) < 40 && s.w && !s.video) {
      this.lastTap = null;
      if (s.s > 1.01) return this.settle(s, 0, 0, 1, [0, 0], 18);
      const scale = Math.min(s.most, Math.max(2.5, innerWidth / s.w, innerHeight / s.h)), [mx, my] = this.bounds(s, scale);
      return this.settle(s, within((innerWidth / 2 - ev.clientX) * (scale - 1), mx), within((innerHeight / 2 - ev.clientY) * (scale - 1), my), scale, [0, 0], 18);
    }
    this.lastTap = [ev.timeStamp, ev.clientX, ev.clientY];
    this.tapped = setTimeout(() => $("view").classList.toggle("bare"), s.video ? 0 : 260);
  }
}

// ---------------------------------------------------------------- videos
function playVideo(entry, entries) {
  const videos = entries.filter(e => kindOf(e.name) === "video" && e.id), at = Math.max(0, videos.indexOf(entry));
  post("play", { ids: (videos.length ? videos : [entry]).slice(Math.max(0, at - 50), at + 51).map(e => e.id), id: entry.id });
}

// ---------------------------------------------------------------- audio
const clockOf = t => {
  t = Math.max(0, Math.floor(t || 0));
  const two = n => String(n).padStart(2, "0"), h = Math.floor(t / 3600);
  return h ? `${h}:${two(Math.floor(t / 60) % 60)}:${two(t % 60)}` : `${Math.floor(t / 60)}:${two(t % 60)}`;
};

function showAudio(first, entries, body) {
  const list = entries.filter(e => kindOf(e.name) === "audio" && canView(e.name)), sound = new Audio(), SPEEDS = [1, 1.25, 1.5, 2, .75];
  let entry = first, dragging = false, saved = 0, speed = 1;
  const box = make("div", "player"), title = make("h2"), bar = make("input"), times = make("div", "times"), now = make("span", "", "0:00"), all = make("span", "", "");
  const keys = make("div", "keys"), fast = make("button", "chip", "Speed 1×");
  const key = (picture, label, run, name = "icon") => {
    const b = make("button", name);
    b.ariaLabel = label;
    b.append(typeof picture === "string" ? icon(picture) : make("b", "", picture[0]));
    b.addEventListener("click", run);
    keys.append(b);
    return b;
  };
  const step = way => list[list.indexOf(entry) + way];
  const play = () => sound.play().catch(e => { if (e.name === "NotAllowedError") drawn(); });
  const jump = by => { sound.currentTime = Math.max(0, Math.min(sound.duration || 0, sound.currentTime + by)); };
  key("previous", "Previous", () => sound.currentTime > 4 || !step(-1) ? sound.currentTime = 0 : open(step(-1)));
  key(["-10"], "Back 10 seconds", () => jump(-10));
  const main = key("play", "Play", () => sound.paused ? play() : sound.pause(), "icon main");
  key(["+10"], "Forward 10 seconds", () => jump(10));
  const after = key("next", "Next", () => step(1) && open(step(1)));
  const keep = () => { if (sound.duration > 600) quiet("place", { id: entry.id, at: sound.currentTime, length: sound.duration }); };
  const drawn = () => {
    main.querySelector("use").setAttribute("href", "phone/icons.svg#" + (sound.paused ? "play" : "pause"));
    main.ariaLabel = sound.paused ? "Play" : "Pause";
    main.classList.toggle("busy", !sound.paused && sound.readyState < 3);
    if (!dragging) { bar.value = sound.currentTime; text(now, clockOf(sound.currentTime)); }
    bar.ariaValueText = clockOf(bar.value);
    bar.style.setProperty("--at", 100 * bar.value / bar.max + "%");
  };
  async function open(e) {
    if (e !== entry) keep();
    entry = e;
    nameView(e, list.length > 1 ? `${list.indexOf(e) + 1} of ${list.length}` : "");
    viewer.facts = [];
    text(title, e.name.replace(/\.[^.]+$/, ""));
    after.disabled = !step(1);
    body.querySelector(".view-fail")?.remove();
    box.hidden = false;
    bar.value = 0;
    text(all, "");
    sound.src = `view/file/${e.id}/${encodeURIComponent(e.name)}`;
    sound.playbackRate = sound.defaultPlaybackRate = speed;
    play();
    const at = await placeOf(e);
    if (at && entry === e) sound.currentTime = at;
  }
  Object.assign(bar, { type: "range", min: 0, max: 1, step: "any", value: 0, ariaLabel: "Position" });
  bar.addEventListener("input", () => { dragging = true; text(now, clockOf(bar.value)); drawn(); });
  bar.addEventListener("change", () => { dragging = false; sound.currentTime = +bar.value; });
  fast.addEventListener("click", () => {
    speed = SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length];
    sound.playbackRate = sound.defaultPlaybackRate = speed;
    text(fast, `Speed ${speed}×`);
  });
  for (const type of ["play", "pause", "waiting", "playing", "canplay", "seeked"]) sound.addEventListener(type, drawn);
  sound.addEventListener("timeupdate", () => { drawn(); if (Math.abs(sound.currentTime - saved) > 15) { saved = sound.currentTime; keep(); } });
  sound.addEventListener("durationchange", () => {
    if (!isFinite(sound.duration)) return;
    bar.max = sound.duration;
    drawn();
    text(all, clockOf(sound.duration));
    viewer.facts = [["Length", clockOf(sound.duration)]];
  });
  sound.addEventListener("ended", () => { keep(); if (step(1)) open(step(1)); });
  sound.addEventListener("error", async () => {
    const e = entry, at = sound.currentTime;
    if (viewer.stop.signal.aborted || !sound.src) return;
    let error = new ViewError(415, "This phone cannot play this format, or the file is damaged.");
    try { await getView(`file/${e.id}/a`, viewer.stop.signal, { Range: "bytes=0-0" }); } catch (x) { error = x; }
    if (e !== entry || viewer.stop.signal.aborted) return;
    box.hidden = true;
    failed(body, e, error, () => open(e).then(() => { if (at) sound.currentTime = at; }));
  });
  times.append(now, all);
  box.append(tile("audio"), title, bar, times, keys, fast);
  body.append(box);
  viewer.leave = () => { keep(); sound.pause(); sound.removeAttribute("src"); sound.load(); };
  open(first);
}
