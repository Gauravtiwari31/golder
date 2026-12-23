"use strict";
// How Golder works, as a film that the page draws itself. Time decides everything: each element has one track of
// keyframes over the whole step, so the same millisecond always gives the same picture. While the film runs the browser
// plays the tracks, when it stands still they are set to the exact moment.
{
const OUTQ = "cubic-bezier(.2, .8, .2, 1)", INQ = "cubic-bezier(.4, 0, 1, .8)", BOTH = "cubic-bezier(.6, 0, .2, 1)";
const HIGH = 780, WIDE = 400;

// ---------------------------------------------------------------- one step
class Scene {
  constructor(step) {
    this.length = step.length;
    this.tracks = new Map();
    this.camera = [];
    this.press = [];                                                // what can be pressed: { el, at }
    this.el = make("div", "t-scene");
    step.draw(this, this.el);
  }

  key(el, at, props, ease) {
    if (!this.tracks.has(el)) this.tracks.set(el, []);
    this.tracks.get(el).push({ at: Math.min(this.length, Math.max(0, at)), props, ease });
    return el;
  }

  enter(el, at, from = "translateY(16px)", time = 360, ease = OUTQ) {
    this.key(el, at, { opacity: 0, transform: from });
    return this.key(el, at + time, { opacity: 1, transform: "none" }, ease);
  }

  leave(el, at, to = "none", time = 220) {
    this.key(el, at, { opacity: 1, transform: "none" });
    return this.key(el, at + time, { opacity: 0, transform: to }, INQ);
  }

  slide(el, at, from, to, time) {
    this.key(el, at, { transform: from });
    return this.key(el, at + time, { transform: to }, from === "none" ? INQ : OUTQ);
  }

  // A finger presses el at this moment. Before that el glows, and whoever presses it then gets there at once.
  tap(el, at, round) {
    const ring = make("i", "t-ring"), finger = make("i", "t-finger");
    if (round) ring.style.borderRadius = round;
    el.append(ring, finger);
    this.key(ring, at - 1300, { opacity: 0, transform: "scale(.96)" });
    this.key(ring, at - 900, { opacity: 1, transform: "none" }, "ease-out");
    this.key(ring, at - 500, { opacity: .3 }, "ease-in-out");
    this.key(ring, at - 100, { opacity: 1 }, "ease-in-out");
    this.key(ring, at + 160, { opacity: 0, transform: "scale(1.06)" }, "ease-out");
    this.key(finger, at - 420, { opacity: 0, transform: "translate(26px, 40px) scale(1.25)" });
    this.key(finger, at - 90, { opacity: 1, transform: "scale(1.1)" }, OUTQ);
    this.key(finger, at, { transform: "scale(.8)" }, "ease-in");
    this.key(finger, at + 260, { opacity: 0, transform: "scale(1.15)" }, "ease-out");
    this.press.push({ el, at });
    return el;
  }

  // The letters appear one after the other.
  type(field, at, words, each = 70) {
    const hint = field.querySelector(".t-hint"), line = field.appendChild(make("span"));
    field.append(line);
    if (hint) { this.key(hint, at, { opacity: .8 }); this.key(hint, at + 1, { opacity: 0 }); }
    [...words].forEach((letter, n) => {
      const one = line.appendChild(make("span", "", letter === " " ? "\u00a0" : letter));
      this.key(one, at + n * each, { opacity: 0 });
      this.key(one, at + n * each + 1, { opacity: 1 });
    });
    const focus = field.appendChild(make("i", "t-focus"));
    this.key(focus, at - 200, { opacity: 0 });
    this.key(focus, at - 80, { opacity: 1 });
    this.key(focus, at + words.length * each + 250, { opacity: 1 });
    this.key(focus, at + words.length * each + 400, { opacity: 0 });
    return at + words.length * each;
  }

  look(at, y) { this.camera.push({ at, y }); }                      // small screens show only a part of the stage

  build(seen) {
    this.stop();
    if (seen < HIGH && this.camera.length) {
      this.tracks.set(this.el, []);
      for (const { at, y } of this.camera) this.key(this.el, at, { transform: `translateY(${-Math.min(HIGH - seen, Math.max(0, y - seen / 2))}px)` }, BOTH);
    } else this.tracks.delete(this.el);
    this.moves = [...this.tracks].map(([el, keys]) => {
      keys.sort((a, b) => a.at - b.at);
      const frames = keys.map(k => ({ offset: k.at / this.length, easing: "linear", ...k.props }));
      keys.forEach((k, n) => { if (n && k.ease) frames[n - 1].easing = k.ease; });
      const start = { offset: 0 }, end = { offset: 1 };
      for (const k of keys) for (const [name, value] of Object.entries(k.props)) { if (!(name in start)) start[name] = value; end[name] = value; }
      const a = el.animate([start, ...frames, end], { duration: this.length, fill: "both" });
      a.pause();
      return a;
    });
  }

  set(ms, playing) {
    for (const a of this.moves) {
      a.pause();
      a.currentTime = Math.min(ms, this.length);
      if (playing) a.play();
    }
  }

  stop() { this.moves?.forEach(a => a.cancel()); this.moves = []; }
}

// ---------------------------------------------------------------- what the steps are drawn with
function add(parent, look, words) { return parent.appendChild(make("div", look, words)); }

function put(el, x, y, w, h) {
  el.style.left = x + "px";
  el.style.top = y + "px";
  if (w) el.style.width = w + "px";
  if (h) el.style.height = h + "px";
  return el;
}

function phone(parent) {
  const body = add(parent, "t-phone"), screen = add(body, "t-screen");
  add(screen, "t-clock", "9:41");
  add(screen, "t-cam");
  return screen;
}

function drawnMark(look = "still") {
  const el = mark();
  el.classList.add("still", look);
  return el;
}

function banner(page) {
  const top = add(page, "t-banner");
  top.append(drawnMark("white"), make("b", "", "Golder"), make("span", "", "Help"));
}

function stepBar(page, done) {
  const box = add(page, "t-steps");
  return ["API keys", "Log in", "Passphrase", "Files"].map((name, n) => {
    const one = box.appendChild(make("span", "", name)), line = one.appendChild(make("i"));
    const fill = make("b");
    line.append(fill);
    if (n >= done) fill.style.opacity = 0;
    return fill;
  });
}

function field(page, label, hint) {
  if (label) add(page, "t-label", label);
  const box = add(page, "t-field");
  if (hint) box.append(make("span", "t-hint", hint));
  return box;
}

function button(page, words, second) { return add(page, "t-button" + (second ? " t-second" : ""), words); }

function check() {
  const c = make("span", "t-check");
  c.append(icon("check"));
  return c;
}

// A landscape as a picture. part: 0 to 3, one quarter of it.
const SKIES = [["#ffd9a8", "#fff4dc", "#d9763d", "#7a3b2e"], ["#a9d8f5", "#fff7dd", "#3f8f7b", "#1f4f52"], ["#c9b8f0", "#ffeedd", "#6a4fa8", "#33265e"], ["#f6c4cf", "#fff3e6", "#b8506f", "#5c2743"], ["#bfe6c8", "#fffbe0", "#4c9a5b", "#22502f"]];
function scenery(n = 0, part) {
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), [sky, sun, hill, near] = SKIES[n % SKIES.length];
  svg.setAttribute("viewBox", part === undefined ? "0 0 100 100" : `${part % 2 * 50} ${part > 1 ? 50 : 0} 50 50`);
  svg.setAttribute("preserveAspectRatio", "xMidYMid slice");
  const shape = (name, props) => { const s = document.createElementNS(NS, name); for (const [k, v] of Object.entries(props)) s.setAttribute(k, v); svg.append(s); };
  shape("rect", { x: -100, y: -100, width: 300, height: 300, fill: sky });
  shape("circle", { cx: 68, cy: 30, r: 11, fill: sun });
  shape("path", { d: "M-100 200V70Q-10 58 12 56 34 38 58 60 80 74 104 54L200 60V200Z", fill: hill });
  shape("path", { d: "M-100 200V88Q8 74 34 80 62 90 104 74L200 70V200Z", fill: near });
  return svg;
}

// Looks like a QR code, but there is no code with 15 squares a side: nothing can read it.
function notACode() {
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), path = document.createElementNS(NS, "path");
  let d = "";
  for (let y = 0; y < 15; y++) for (let x = 0; x < 15; x++) {
    const corner = (x < 5 && y < 5) || (x > 9 && y < 5) || (x < 5 && y > 9);
    if (!corner && (x * 7 + y * 13 + x * y * 3) % 5 < 2) d += `M${x} ${y}h1v1h-1z`;
  }
  for (const [x, y] of [[0, 0], [11, 0], [0, 11]]) d += `M${x} ${y}h4v4h-4zM${x + .8} ${y + .8}v2.4h2.4v-2.4zM${x + 1.4} ${y + 1.4}h1.2v1.2h-1.2z`;
  svg.setAttribute("viewBox", "0 0 15 15");
  path.setAttribute("d", d);
  svg.append(path);
  return svg;
}

function fillBar(s, bar, at) {
  s.key(bar, at, { opacity: 0, transform: "translateX(-100%)" });
  s.key(bar, at + 1, { opacity: 1, transform: "translateX(-100%)" });
  s.key(bar, at + 500, { transform: "none" }, OUTQ);
}

function finish(s, screen, at, words, y) {
  const done = put(add(screen, "t-tag"), 75, y, 210);
  done.style.background = "var(--navy)";
  done.append(check(), words);
  s.enter(done, at, "translateY(20px) scale(.9)", 420);
}

// The files of Golder: head, chips, the row for sorting and the bar with the arrow.
function filesPage(screen, title) {
  const page = add(screen, "t-page"), chips = put(add(page, "t-row"), 18, 84), sort = put(add(page, "t-row t-sort"), 12, 128), nav = add(screen, "t-nav");
  page.append(put(icon("search"), 270, 42), put(icon("grid"), 314, 42));
  page.prepend(make("div", "t-h", title));
  ["All", "Photos", "Videos", "Audio"].forEach(name => add(chips, "t-chip", name));
  const order = make("span", "", "A to Z");
  sort.append(icon("sort"), order);
  let up;
  for (const [name, label] of [["files", "Files"], ["photos", "Photos"], ["arrow"], ["activity", "Activity"], ["settings", "Settings"]]) {
    const b = add(nav, label ? "t-tab" : "t-add");
    if (label) b.append(icon(name), make("span", "", label));
    else {
      const box = add(b, "t-add-box");
      up = { add: b, dark: add(box, "t-add-dark"), level: add(box, "t-add-level"), arrow: box.appendChild(icon(name)) };
    }
  }
  return { page, sort, order, nav, ...up };
}

function fileRow(page, n, kind, name, note, sky) {
  const row = put(add(page, "t-file"), 10, 164 + n * 62), box = tile(kind), words = make("div");
  if (sky !== undefined) box.replaceChildren(scenery(sky));
  words.append(make("b", "", name), make("small", "", note));
  row.append(box, words);
  return row;
}

const outro = make("div", "tour-outro");
outro.setAttribute("aria-hidden", "true");
outro.append(drawnMark(), make("b", "", "Golder"), make("span", "", "Unofficial Telegram app"));

// ---------------------------------------------------------------- the steps
const STEPS = [
  { length: 7000, room: [84, 714], title: "Your Telegram becomes your drive", text: "Golder encrypts your files on this phone and keeps them in your own Telegram account.", small: "Golder is an unofficial app, not made by Telegram.",
    picture: "A photo is cut into four pieces. Each piece gets a lock and goes into a private channel.",
    draw(s, el) {
      const here = put(add(el, "t-tag"), 0, 96), there = put(add(el, "t-channel"), 40, 476, 320, 226), head = add(there, "t-head");
      here.append(icon("phone"), "On your phone");
      put(here, 116, 96, 168);
      head.append(icon("lock"));
      const words = add(head, "");
      words.append(make("b", "", "Private channel"), make("br"), make("small", "", "In your Telegram account, only for you"));
      s.enter(here, 200);
      s.leave(here, 3900);
      s.enter(there, 300, "translateY(40px)", 600);
      const photo = put(add(el, "t-photo"), 126, 172, 148, 148);
      photo.append(scenery(0));
      s.key(photo, 250, { opacity: 0, transform: "translateY(-40px)" });
      s.key(photo, 700, { opacity: 1, transform: "none" }, OUTQ);
      s.key(photo, 1500, { opacity: 1 });
      s.key(photo, 1501, { opacity: 0 });
      for (let n = 0; n < 4; n++) {
        const col = n % 2, row = n > 1 ? 1 : 0, piece = add(el, "t-piece"), sealed = add(piece, "t-sealed");
        const x = 126 + col * 74, y = 172 + row * 74, tx = 46 + n * 78, ty = 350, slot = put(add(there, "t-slot"), 18 + col * 146, 78 + row * 68, 136, 56), part = put(add(there, "t-part", `Part ${n + 1}`), 18 + col * 146 + 58, 78 + row * 68, 78, 56);
        put(piece, x, y);
        piece.prepend(scenery(0, n));
        sealed.append(icon("lock"));
        const inX = 40 + 18 + col * 146 + 30 - 37, inY = 476 + 78 + row * 68 + 28 - 37;
        const row1 = `translate(${tx - x}px, ${ty - y}px)`, goal = `translate(${inX - x}px, ${inY - y}px) scale(.62)`, off = n * 130;
        s.key(piece, 1499, { opacity: 0 });
        s.key(piece, 1500, { opacity: 1, transform: "none" });
        s.enter(part, 4600 + off, "translateX(-8px)", 260);
        s.key(piece, 1750, { transform: `translate(${col ? 7 : -7}px, ${row ? 7 : -7}px)` }, OUTQ);
        s.key(piece, 2000 + off / 2, { transform: `translate(${col ? 7 : -7}px, ${row ? 7 : -7}px)` });
        s.key(piece, 2600 + off / 2, { transform: row1 }, BOTH);
        s.key(sealed, 2800 + off, { opacity: 0, transform: "scale(.4)" });
        s.key(sealed, 3150 + off, { opacity: 1, transform: "none" }, "cubic-bezier(.3, 1.35, .5, 1)");
        s.key(piece, 3900 + off, { transform: row1 });
        s.key(piece, 4600 + off, { transform: goal }, BOTH);
        s.key(slot, 4500 + off, { opacity: .55 });
        s.key(slot, 4700 + off, { opacity: .9 });
      }
      const safe = put(add(el, "t-tag"), 104, 408, 192), done = check();
      safe.append(done, "Encrypted and safe");
      s.enter(safe, 5300, "translateY(14px) scale(.9)", 420);
      s.look(0, 260); s.look(3700, 260); s.look(4700, 520);
    } },

  { length: 16300, close: true, count: 1, title: "Get your API ID and API Hash", text: "Log in at my.telegram.org. The code arrives inside the Telegram app, not by SMS.", small: "Free, takes 2 minutes, only once.",
    picture: "The website my.telegram.org: phone number, login code, API development tools, a short form, and then the App api_id and App api_hash to copy.",
    draw(s, el) {
      const screen = phone(el), address = add(screen, "t-address");
      address.append(icon("lock"), "my.telegram.org");
      // Each part of the website is a page that leaves when the next one comes.
      const page = (from, to) => {
        const p = add(screen, "t-page t-web");
        if (from) s.enter(p, from, "translateX(40px)", 300);
        if (to) s.leave(p, to, "translateX(-30px)", 180);
        return p;
      };
      const one = page(0, 2700);
      add(one, "t-h", "Your phone number");
      add(one, "t-p", "With the country code");
      s.type(field(one, "", "+91"), 500, "+91 00000 00000", 75);
      s.tap(button(one, "Next"), 2500);

      const two = page(2800, 5700), note = add(screen, "t-note"), said = make("div");
      add(two, "t-h", "Confirmation code");
      add(two, "t-p", "We sent it to your Telegram app");
      s.type(field(two, "", "Code"), 4200, "\u2022".repeat(9), 75);
      s.tap(button(two, "Sign in"), 5500);
      said.append(make("b", "", "Telegram app"), make("small", "", "Your login code has arrived"));
      const bell = tile("text");
      bell.replaceChildren(icon("bell"));
      note.append(bell, said);
      s.enter(note, 3150, "translateY(-90px)", 420);
      s.leave(note, 5200, "translateY(-90px)", 260);

      const three = page(5800, 7400);
      add(three, "t-h", "Your account");
      const tools = add(three, "t-line", "API development tools"), other = add(three, "t-line", "Log out");
      tools.append(icon("chevron"));
      other.append(icon("chevron"));
      s.tap(tools, 7200, "13px");

      const four = page(7500, 13300);
      add(four, "t-h", "Create an application");
      s.type(field(four, "App title, without the word Telegram"), 8000, "My Drive App", 75);
      s.type(field(four, "Short name"), 9400, "mydriveapp1", 75);
      add(four, "t-label", "Platform");
      const desktop = add(four, "t-line", "Desktop"), chosen = check();
      desktop.style.color = "var(--ink)";
      chosen.style.marginLeft = "auto";
      desktop.append(chosen);
      s.enter(chosen, 10800, "scale(.4)", 260);
      s.tap(button(four, "Create application"), 13100);

      const five = page(13400);
      add(five, "t-h", "Copy both values");
      add(five, "t-p", "Keep the hash secret, like a password.");
      [["App api_id", "1234567"], ["App api_hash", "\u2022".repeat(14)]].forEach(([name, value], n) => {
        const row = add(five, "t-value"), words = add(row, ""), copy = add(row, "t-copy"), done = check();
        words.append(make("small", "", name), make("b", "", value));
        copy.append(icon("copy"), done);
        s.enter(done, 14600 + n * 800, "scale(.4)", 260);
        s.tap(copy, 14550 + n * 800, "17px");
      });
      s.look(0, 250); s.look(7500, 250); s.look(8000, 330); s.look(10900, 330); s.look(11400, 420); s.look(13300, 420); s.look(13500, 250);
    } },

  { length: 6000, close: true, count: 2, title: "Paste them into Golder", text: "Then press Save and continue. Golder saves both only on this phone.",
    picture: "The first page of Golder. API ID and API Hash are filled in, then Save and continue is pressed.",
    draw(s, el) {
      const screen = phone(el), page = add(screen, "t-page");
      banner(page);
      const bars = stepBar(page, 1);
      add(page, "t-h", "Connect your Telegram account");
      add(page, "t-p", "Enter the API ID and API Hash from my.telegram.org.");
      s.type(field(page, "API ID", "1234567"), 700, "1234567", 40);
      s.type(field(page, "API Hash"), 1700, "\u2022".repeat(22), 28);
      s.tap(button(page, "Save and continue"), 3800);
      finish(s, screen, 4300, "Keys are saved", 560);
      fillBar(s, bars[1], 4300);
      s.look(0, 250); s.look(600, 250); s.look(1300, 400); s.look(4000, 420);
    } },

  { length: 7800, close: true, count: 3, title: "Log in to Telegram", text: "Enter your phone number, then the code from the Telegram app. Or scan the QR code with another phone.", small: "Never give the code to anybody.",
    picture: "The login page of Golder. The page Phone number is opened, the number and the code from the Telegram app are entered, then Log in is pressed.",
    draw(s, el) {
      const screen = phone(el), page = add(screen, "t-page"), note = add(screen, "t-note"), said = make("div"), bell = tile("text");
      banner(page);
      const bars = stepBar(page, 2);
      add(page, "t-h", "Log in to Telegram");
      const tabs = add(page, "t-tabs"), light = add(tabs, "t-tab-light"), qrTab = add(tabs, "", "QR code"), numberTab = add(tabs, "", "Phone number");
      s.key(light, 2000, { transform: "none" });
      s.key(light, 2260, { transform: "translateX(100%)" }, OUTQ);
      s.key(qrTab, 2000, { opacity: 1 });
      s.key(qrTab, 2260, { opacity: .7 });
      s.tap(numberTab, 2000, "13px");

      const scan = put(add(page, "t-pane"), 18, 256, 324), code = add(scan, "t-qr");
      code.append(notACode());
      add(scan, "t-p", "On another phone, open Telegram, then Settings, Devices, Link Desktop Device.");
      s.leave(scan, 2060, "translateX(-24px)", 200);

      const pane = put(add(page, "t-pane"), 18, 240, 324);
      s.enter(pane, 2200, "translateX(24px)", 300);
      s.type(field(pane, "Phone number", "+91 00000 00000"), 2500, "+91 00000 00000", 62);
      s.tap(button(pane, "Send code"), 3900);
      const more = add(pane, "");
      s.enter(more, 4100, "translateY(14px)", 300);
      s.type(field(more, "Login code"), 5000, "\u2022".repeat(5), 90);
      s.tap(button(more, "Log in"), 6200);
      said.append(make("b", "", "Telegram app"), make("small", "", "Your login code has arrived"));
      bell.replaceChildren(icon("bell"));
      note.append(bell, said);
      s.enter(note, 4200, "translateY(-90px)", 420);
      s.leave(note, 5700, "translateY(-90px)", 260);
      fillBar(s, bars[2], 6500);
      finish(s, screen, 6500, "You are logged in", 640);
      s.look(0, 330); s.look(2400, 330); s.look(4000, 360); s.look(4500, 470); s.look(6300, 470); s.look(6700, 560);
    } },

  { length: 7000, close: true, count: 4, title: "Choose a passphrase", text: "Four or five random words, at least 12 letters. It locks all your files.", small: "Nobody can reset it. Write it down or keep it in a password manager.",
    picture: "Four random words fly into the field for the vault passphrase. It is repeated, then Create vault is pressed.",
    draw(s, el) {
      const screen = phone(el), page = add(screen, "t-page");
      banner(page);
      const bars = stepBar(page, 3);
      add(page, "t-h", "Create a vault passphrase");
      add(page, "t-p", "You need it on every new device.");
      const first = field(page, "Vault passphrase"), second = field(page, "Repeat the passphrase");
      s.tap(button(page, "Create vault"), 4900);
      const hint = put(add(page, "t-p t-abs", "Think of your own words, not these"), 18, 510, 324);
      hint.style.textAlign = "center";
      s.enter(hint, 200);
      s.leave(hint, 2900);
      ["maple", "window", "seven", "guitar"].forEach((word, n) => {
        const chip = put(add(page, "t-word", word), 42 + n % 2 * 142, 546 + (n > 1 ? 54 : 0), 134, 44), go = 1300 + n * 380;
        s.key(chip, 250 + n * 140, { opacity: 0, transform: "scale(.8)" });
        s.key(chip, 550 + n * 140, { opacity: 1, transform: "none" }, "cubic-bezier(.3, 1.35, .5, 1)");
        s.key(chip, go, { opacity: 1, transform: "none" });
        s.key(chip, go + 330, { opacity: 1, transform: `translate(${(n % 2 ? -142 : 0) + n * 40 - 40}px, ${-272 - (n > 1 ? 54 : 0)}px) scale(.5)` }, BOTH);
        s.key(chip, go + 400, { opacity: 0 });
      });
      s.type(first, 1660, "\u2022".repeat(24), 62);
      s.type(second, 3500, "\u2022".repeat(24), 32);
      const safe = put(add(screen, "t-card"), 18, 530, 324), words = make("div");
      words.append(make("b", "", "Write it down now"), make("small", "", "Without it, nobody can open your files, not even you."));
      safe.append(icon("lock"), words);
      s.enter(safe, 5250, "translateY(30px)", 420);
      fillBar(s, bars[3], 5250);
      s.look(0, 440); s.look(3000, 440); s.look(3400, 380); s.look(4900, 420); s.look(5500, 480);
    } },

  { length: 9000, count: 5, title: "Upload", text: "Press the arrow and choose your files. The arrow fills up while they are on their way.", small: "It goes on when you leave the app.",
    picture: "The arrow button is pressed, three photos are chosen and uploaded. A notification shows how far it is and has a Pause button.",
    draw(s, el) {
      const screen = phone(el), list = filesPage(screen, "My files"), names = [["Lake.jpg", 1], ["Harbour.jpg", 2], ["Garden.jpg", 4]];
      ["College|4 files", "Trip to the hills|18 files"].forEach((one, n) => fileRow(list.page, n, "folder", ...one.split("|")));
      s.tap(list.add, 1300, "24px");

      const shade = add(screen, "t-shade"), sheet = add(screen, "t-sheet");
      sheet.append(make("b", "", "Add to My files"));
      const pick = add(sheet, "t-choice", "Upload files"), folder = add(sheet, "t-choice", "New folder");
      pick.prepend(icon("upload"));
      folder.prepend(icon("folder-add"));
      s.key(shade, 1400, { opacity: 0 });
      s.key(shade, 1650, { opacity: 1 });
      s.key(shade, 2650, { opacity: 1 });
      s.key(shade, 2850, { opacity: 0 });
      s.key(sheet, 1400, { transform: "translateY(105%)" });
      s.key(sheet, 1750, { transform: "none" }, OUTQ);
      s.key(sheet, 2650, { transform: "none" });
      s.key(sheet, 2850, { transform: "translateY(105%)" }, INQ);
      s.tap(pick, 2500, "17px");

      const picker = add(screen, "t-page t-front");
      s.enter(picker, 2800, "translateY(40px)", 300);
      s.leave(picker, 4900, "translateY(40px)", 200);
      add(picker, "t-h", "Choose files");
      [1, 3, 2, 0, 4, 1].forEach((sky, n) => {
        const photo = put(add(picker, "t-photo"), 18 + n % 3 * 110, 92 + (n > 2 ? 110 : 0), 104, 104), at = [3400, 0, 3700, 0, 4000][n];
        photo.append(scenery(sky));
        if (!at) return;
        const c = photo.appendChild(check());
        s.enter(c, at, "scale(.4)", 240);
      });
      const done = put(button(picker, "Select"), 18, 330, 324);
      done.classList.add("t-abs");
      s.tap(done, 4700);

      s.key(list.dark, 5000, { opacity: 0 });
      s.key(list.dark, 5150, { opacity: 1 });
      s.key(list.level, 5000, { opacity: 0, transform: "scaleY(0)" });
      s.key(list.level, 5150, { opacity: 1, transform: "scaleY(.06)" });
      s.key(list.level, 7700, { opacity: 1, transform: "none" }, "linear");
      s.key(list.dark, 7900, { opacity: 0 });
      s.key(list.arrow, 7700, { opacity: 1, transform: "none" });
      s.key(list.arrow, 7950, { opacity: 0, transform: "translateY(-34px)" }, INQ);
      s.key(list.arrow, 7951, { opacity: 0, transform: "translateY(34px)" });
      s.key(list.arrow, 8250, { opacity: 1, transform: "none" }, OUTQ);
      names.forEach(([name, sky], n) => s.enter(fileRow(list.page, n + 2, "photo", name, "2.4 MB", sky), 5900 + n * 800, "translateY(18px)", 340));

      const note = add(screen, "t-note t-loud"), head = add(note, "t-row"), line = add(note, "t-progress"), fill = add(line, ""), keys = add(note, "t-row t-keys");
      head.append(drawnMark(), make("b", "", "Uploading 3 files"));
      keys.append(make("span", "", "Pause"), make("span", "", "Cancel"));
      s.enter(note, 5100, "translateY(-130px)", 420);
      s.key(fill, 5150, { transform: "scaleX(0)" });
      s.key(fill, 7700, { transform: "none" }, "linear");
      s.leave(note, 8000, "translateY(-130px)", 260);
      s.look(0, 600); s.look(2600, 600); s.look(2900, 250); s.look(5000, 250); s.look(7300, 250); s.look(7700, 560);
    } },

  { length: 12000, title: "Open it here", text: "Photos, videos, PDF and Excel files open in Golder. Hold a file to select it, then move or share it.",
    picture: "A photo, a video, a PDF file and an Excel file open one after the other. Then two files are selected and moved into a folder, and the list is sorted.",
    draw(s, el) {
      const screen = phone(el), list = filesPage(screen, "My files");
      const folder = fileRow(list.page, 0, "folder", "Trip to the hills", "18 files");
      const rows = [["photo", "Sunset.jpg", "2.4 MB", 0], ["video", "Clip.mp4", "23.8 MB"], ["pdf", "Report.pdf", "840 KB"], ["sheet", "Budget.xlsx", "16.7 KB"]].map((one, n) => fileRow(list.page, n + 1, ...one));
      const open = (n, at) => {
        s.tap(rows[n], at, "14px");
        const view = add(screen, "t-view"), bar = add(view, "t-viewbar");
        bar.append(icon("back"), make("b", "", rows[n].querySelector("b").textContent));
        s.slide(view, at + 120, "translateY(102%)", "none", 320);
        s.slide(view, at + 1400, "none", "translateY(102%)", 240);
        return add(view, "t-viewbody");
      };
      open(0, 700).append(scenery(0));

      const film = open(1, 2500), line = add(film, "t-progress"), played = add(line, "");
      film.prepend(scenery(1));
      film.append(icon("pause"));
      s.key(played, 2700, { transform: "scaleX(.1)" });
      s.key(played, 4000, { transform: "scaleX(.42)" }, "linear");

      const paper = add(open(2, 4300), "t-paper");
      add(paper, "t-paper-h", "Report");
      for (const w of [100, 94, 97, 60, 0, 100, 92, 98, 95, 40]) add(paper, "t-words").style.width = w + "%";

      const table = add(open(3, 6100), "t-table");
      [["", "A", "B", "C"], [1, "Month", "Rent", "Food"], [2, "April", "9,000", "4,200"], [3, "May", "9,000", "3,900"], [4, "June", "9,000", "4,450"], [5, "Total", "27,000", "12,550"]].forEach(line => line.forEach(v => add(table, "", String(v))));

      // Select with a long press, move into the folder, sort.
      const mark = (row, at) => {
        const tint = make("i", "t-tint"), c = check();
        row.prepend(tint);
        row.append(c);
        c.classList.add("t-picked");
        s.key(tint, at, { opacity: 0 });
        s.key(tint, at + 160, { opacity: 1 });
        s.enter(c, at, "scale(.4)", 240);
      };
      s.tap(rows[0], 8000, "14px");
      mark(rows[0], 8000);
      s.tap(rows[1], 8700, "14px");
      mark(rows[1], 8700);
      const actions = add(screen, "t-nav");
      let move;
      for (const [name, label] of [["move", "Move"], ["download", "Save"], ["share", "Share"], ["trash", "Delete"]]) {
        const b = add(actions, "t-tab");
        b.append(icon(name), make("span", "", label));
        move ||= b;
      }
      s.slide(list.nav, 8050, "none", "translateY(110px)", 220);       // one bar goes, then the other comes
      s.slide(actions, 8280, "translateY(90px)", "none", 300);
      s.slide(actions, 9700, "none", "translateY(90px)", 220);
      s.slide(list.nav, 9930, "translateY(110px)", "none", 320);
      s.tap(move, 9500, "18px");
      [0, 1].forEach(n => {
        s.key(rows[n], 9650 + n * 90, { opacity: 1, transform: "none" });
        s.key(rows[n], 10050 + n * 90, { opacity: 0, transform: `translateY(${-62 * (n + 1)}px) scale(.7)` }, INQ);
      });
      s.key(folder, 10050, { transform: "none" });
      s.key(folder, 10180, { transform: "scale(1.04)" }, "ease-out");
      s.key(folder, 10400, { transform: "none" }, OUTQ);
      s.tap(list.sort, 11000, "12px");
      list.order.textContent = "Newest first";
      rows[3].classList.add("t-above");
      const byName = list.sort.appendChild(make("span", "t-order", "A to Z"));
      s.key(list.order, 11000, { opacity: 1 });
      s.key(list.order, 11080, { opacity: 0 });
      s.key(byName, 11080, { opacity: 0 });
      s.key(byName, 11200, { opacity: 1 });
      [2, 3].forEach(n => {
        s.key(rows[n], 10100, { transform: "none" });
        s.key(rows[n], 10450, { transform: "translateY(-124px)" }, OUTQ);
        s.key(rows[n], 11050, { transform: "translateY(-124px)" });
        s.key(rows[n], 11450, { transform: `translateY(${n === 2 ? -62 : -186}px)` }, BOTH);
      });
      s.look(0, 330); s.look(8700, 330); s.look(9200, 600); s.look(9650, 600); s.look(9950, 250);
    } },

  { length: 8000, room: [58, 732], title: "The same files on your computer", text: "On Windows and Mac your files are a normal drive. Log in there with the same account and passphrase.", small: "The link is in Settings, Golder for your computer.",
    picture: "A phone and a laptop show the same folder. A file that is added on one of them appears on the other.",
    draw(s, el) {
      const laptop = put(add(el, "t-laptop"), 18, 70, 364, 250), window_ = add(laptop, "t-window"), title = add(window_, "t-row");
      title.append(icon("drive"), make("b", "", "Golder"));
      add(el, "t-base").style.cssText = "left:0;top:320px";
      const small = put(add(el, "t-phone t-little"), 118, 420, 164, 300), screen = add(small, "t-screen");
      add(screen, "t-h", "My files");
      s.enter(laptop, 100, "translateY(24px)", 420);
      s.enter(el.querySelector(".t-base"), 100, "translateY(24px)", 420);
      s.enter(small, 300, "translateY(40px)", 480);
      const row = (parent, n, kind, name) => {
        const r = put(add(parent, "t-mini"), 0, 46 + n * 42);
        r.append(tile(kind), make("span", "", name));
        return r;
      };
      // The third goes the other way: from the computer to the phone.
      [["photo", "Sunset.jpg", 1], ["pdf", "Report.pdf", 1], ["sheet", "Budget.xlsx", 0]].forEach(([kind, name, up], n) => {
        const here = row(screen, n, kind, name), there = row(window_, n, kind, name), at = 900 + n * 1250, box = put(add(el, "t-sealed t-flying"), 179, up ? 440 : 250);
        box.append(icon("lock"));
        s.enter(up ? here : there, at, "translateY(12px)", 300);
        s.key(box, at + 250, { opacity: 0, transform: "scale(.4)" });
        s.key(box, at + 420, { opacity: 1, transform: "none" });
        s.key(box, at + 850, { opacity: 1, transform: `translateY(${up ? -190 : 190}px)` }, BOTH);
        s.key(box, at + 960, { opacity: 0, transform: `translateY(${up ? -190 : 190}px) scale(.4)` });
        s.enter(up ? there : here, at + 900, "translateY(12px)", 300);
      });
      const same = put(add(el, "t-tag"), 100, 352, 200);
      same.append(check(), "Always the same files");
      s.enter(same, 4700, "translateY(10px) scale(.9)", 420);
      s.key(outro, 5700, { opacity: 0 });
      s.key(outro, 6200, { opacity: 1 }, "ease-out");
      s.look(0, 390);
    } },
];

const STARTS = STEPS.map((_, n) => STEPS.slice(0, n).reduce((sum, s) => sum + s.length, 0));
const LENGTH = STEPS.reduce((sum, s) => sum + s.length, 0);
const stepAt = ms => { let n = STEPS.length - 1; while (n && STARTS[n] > ms) n--; return n; };

// ---------------------------------------------------------------- the stage: shows one step in a box of any size
class Stage {
  constructor(box, zoom, words) {
    this.box = box;
    this.zoom = zoom;
    this.words = words;                                             // the texts move with the clock too
    this.el = make("div", "t-stage");
    this.scenes = [];
    this.now = -1;
    box.replaceChildren(this.el);
    this.fit();
  }

  fit() {
    const w = this.box.clientWidth, h = this.box.clientHeight;
    if (!w || !h) return;
    const probe = document.body.appendChild(make("span", "", "H"));       // Android makes text larger, the drawn phone must not grow
    probe.style.cssText = "position:absolute;visibility:hidden;font-size:100px;line-height:1;display:block";
    this.el.style.setProperty("--z", 100 / (probe.offsetHeight || 100));
    probe.remove();
    this.size = [w, h, innerWidth > innerHeight];
    this.scenes.forEach((s, n) => s.build(this.view(n).seen));
    this.place();
  }

  // How large a step is drawn. Beside the words there is room for all of it, or for a large phone that runs out of the
  // picture below. Above the words the phone is as wide as it can be, and the camera shows the part that matters.
  view(n) {
    const [w, h, wide] = this.size, { room = [4, 776], close } = STEPS[n], whole = Math.min(w / WIDE, h / HIGH);
    if (this.zoom || !wide) {
      const scale = this.zoom || (whole > .67 ? whole * .985 : Math.min(w / WIDE, .8));
      return { scale, seen: Math.min(HIGH, h / scale), y: Math.max(0, h - HIGH * scale) / 2 };
    }
    const [top, bottom] = close ? [4, 530] : room, scale = Math.min(w / WIDE, h / (bottom - top));
    return { scale, seen: close ? Math.min(HIGH, h / scale) : HIGH, y: close ? 0 : (h - (bottom + top) * scale) / 2 };
  }

  place() {
    if (this.now < 0) return;
    const { scale, y } = this.view(this.now);
    this.el.style.transform = `translate(${(this.size[0] - WIDE * scale) / 2}px, ${y}px) scale(${scale})`;
  }

  scene(n) {
    if (!this.scenes[n]) {
      const s = this.scenes[n] = new Scene(STEPS[n]);
      this.el.append(s.el);
      if (this.words) {
        const w = this.words.children[n];
        s.enter(w, 80, "translateY(12px)", 380);
        if (n < STEPS.length - 1) s.leave(w, STEPS[n].length - 200, "none", 200);
      }
      s.build(this.view(n).seen);
    }
    return this.scenes[n];
  }

  set(ms, playing) {
    const n = stepAt(ms);
    if (n !== this.now) {
      this.scenes[this.now]?.set(0, false);
      this.scenes[this.now]?.el.classList.remove("on");
      this.now = n;
      this.scene(n).el.classList.add("on");
      this.place();
    }
    this.scene(n).set(ms - STARTS[n], playing);
    return n;
  }
}

// ---------------------------------------------------------------- the player
const box = make("dialog", "tour"), bars = make("div", "tour-bars"), picture = make("div", "tour-picture"), words = make("div", "tour-words"), foot = make("div", "tour-foot"), extra = make("div", "tour-extra"), keys = make("div", "tour-keys");
box.id = "tour";
box.tabIndex = -1;
box.setAttribute("aria-label", "How Golder works");
picture.setAttribute("role", "img");
const roundButton = (name, label, run) => { const b = make("button", "icon"); b.append(icon(name)); b.setAttribute("aria-label", label); b.addEventListener("click", run); return b; };
STEPS.forEach((step, n) => {
  const b = make("button"), line = make("i"), one = make("div");
  line.append(make("b"));
  b.append(line);
  b.setAttribute("aria-label", `Part ${n + 1} of ${STEPS.length}: ${step.title}`);
  b.addEventListener("click", () => go(n));
  bars.append(b);
  if (step.count) one.append(make("small", "", `Step ${step.count} of ${STEPS.filter(s => s.count).length}`));
  one.append(make("h2", "", step.title), make("p", "", step.text));
  if (step.small) one.append(make("p", "", step.small));
  words.append(one);
});
const closing = roundButton("close", "Close", () => close()), before = roundButton("previous", "Step back", () => go(step - 1)), after = roundButton("next", "Next step", () => go(step + 1));
const hold = roundButton("pause", "Pause", () => playing ? set(time(), false) : set(at >= LENGTH ? 0 : at, true));
closing.classList.add("tour-x");
bars.append(closing);
const loud = roundButton("volume", "Turn the sound off", () => {
  sound = !sound;
  loud.replaceChildren(icon(sound ? "volume" : "mute"));
  loud.setAttribute("aria-label", sound ? "Turn the sound off" : "Turn the sound on");
  hear();
});
keys.append(before, hold, after, loud);
const link = make("a", "", "Open my.telegram.org"), start = make("button", "primary", "Start"), demo = make("button", "", "Try the demo");
link.href = "https://my.telegram.org";
link.target = "_blank";
link.rel = "noreferrer";
start.addEventListener("click", () => close());
demo.addEventListener("click", () => { close(); $("demo-start").click(); });
extra.append(link, demo, start);
foot.append(keys, extra);
box.append(bars, picture, words, foot, outro);
document.body.append(box);

let stage = null, peekStage = null, at = 0, since = 0, playing = false, step = 0;
const time = () => playing ? Math.min(LENGTH, at + performance.now() - since) : at;

// The one place that moves the clock.
function set(ms, play) {
  at = Math.min(LENGTH, Math.max(0, ms));
  since = performance.now();
  playing = play && at < LENGTH && !calm.matches;
  step = stage.set(at, playing);
  paint(at);
  hear();
  if (playing) requestAnimationFrame(tick);
}

// The voice keeps to the film. The music runs on by itself, very low, whichever step is seen. Pressing what glows skips
// up to a second of the film: then the voice finishes its sentence and is brought back at the next step.
let sound = true, voice = null, music = null;
function hear(late = 1.5) {
  if (!playing || !sound) return [voice, music].forEach(a => a?.pause());
  if (!voice) {
    [voice, music] = ["voice", "music"].map(name => new Audio(`phone/tour_${name}.opus`));
    music.loop = true;
  }
  const t = time() / 1000;
  if (Math.abs(voice.currentTime - t) > (voice.paused ? .15 : late)) voice.currentTime = t;
  for (const a of [voice, music]) if (a.paused) a.play().catch(() => {});          // without sound the film is complete too
}

function tick() {
  if (!playing || !box.open) return;
  const t = time();
  if (t >= LENGTH) return set(LENGTH, false);
  if (stepAt(t) !== step) { step = stage.set(t, true); hear(.3); }
  else if (step < STEPS.length - 1 && t - STARTS[step] > 700) stage.scene(step + 1);      // ready before it is needed
  if (music) music.volume = Math.min(1, (LENGTH - t) / 2500);
  paint(t);
  requestAnimationFrame(tick);
}

let painted = "";
function paint(t) {
  STEPS.forEach((s, n) => { bars.children[n].firstChild.firstChild.style.transform = `scaleX(${calm.matches ? +(n <= step) : Math.min(1, Math.max(0, (t - STARTS[n]) / s.length))})`; });
  const last = step === STEPS.length - 1, now = [step, playing].join();
  if (painted === now) return;
  painted = now;
  picture.setAttribute("aria-label", STEPS[step].picture);
  [...words.children].forEach((w, n) => { w.setAttribute("aria-hidden", String(n !== step)); });
  bars.querySelectorAll("button").forEach((b, n) => { b.ariaCurrent = n === step ? "step" : null; });
  link.hidden = step !== 1;
  start.hidden = !last;
  demo.hidden = !last || document.body.dataset.stage !== "setup" || $("demo-offer").hidden;
  hold.hidden = calm.matches || (last && !playing);
  after.hidden = last;
  loud.hidden = calm.matches;
  hold.replaceChildren(icon(playing ? "pause" : "play"));
  hold.setAttribute("aria-label", playing ? "Pause" : "Play");
  before.disabled = step === 0;
}

// Without movement each step is the picture of its end.
function go(n) {
  if (n < 0 || n >= STEPS.length) return;
  if (calm.matches) set(STARTS[n] + STEPS[n].length - 201, false);        // just before the words leave
  else set(STARTS[n], true);
}

function show(ms) {
  if (!box.open) {
    box.showModal();
    box.focus({ preventScroll: true });
    step = stepAt(ms);
    painted = "";
    paint(ms);                                                      // first the buttons, they decide how much room the picture has
    if (stage) stage.fit(); else stage = new Stage(picture, 0, words);
    peekStage?.pause();
    setTimeout(tellBack);
    quiet("screen", { black: true });                                // the clock of the phone in white
  }
  set(ms, false);
}

function close() { if (box.open) box.close(); }
box.addEventListener("close", () => { set(time(), false); peekStage?.play(); quiet("screen", { black: false }); });
new ResizeObserver(() => { if (box.open && stage) { stage.fit(); set(time(), playing); } }).observe(picture);
addEventListener("resize", () => { if (peekStage) { peekStage.fit(); if (!box.open) peekStage.play(); } });
document.addEventListener("visibilitychange", () => { if (document.hidden) { if (box.open && playing) set(time(), false); peekStage?.pause(); } else if (!box.open) peekStage?.play(); });

// A finger on the picture: hold stands still, left and right third go back and forward, a swipe too. What glows can be pressed.
let finger = null;
picture.addEventListener("pointerdown", e => {
  if (!e.isPrimary) return;
  finger = { x: e.clientX, when: performance.now(), playing };
  picture.setPointerCapture(e.pointerId);
  if (playing) set(time(), false);
});
picture.addEventListener("pointerup", e => {
  if (!finger) return;
  const { x, when, playing: before } = finger, moved = e.clientX - x, r = picture.getBoundingClientRect();
  finger = null;
  if (Math.abs(moved) > 40) return go(step + (moved < 0 ? 1 : -1));
  if (performance.now() - when > 260) return set(at, before);
  const now = at - STARTS[step], hit = stage.scene(step).press.find(p => {
    const b = p.el.getBoundingClientRect();
    return now < p.at && now > p.at - 1300 && e.clientX > b.left - 14 && e.clientX < b.right + 14 && e.clientY > b.top - 14 && e.clientY < b.bottom + 14;
  });
  if (hit) return set(STARTS[step] + hit.at, true);
  const third = (e.clientX - r.left) / r.width;
  if (third < 1 / 3) return step ? go(step - 1) : go(0);
  if (third > 2 / 3) return step < STEPS.length - 1 ? go(step + 1) : set(LENGTH, false);
  set(at >= LENGTH ? STARTS[step] : at, !before);
});
picture.addEventListener("pointercancel", () => { if (finger) set(at, finger.playing); finger = null; });
box.addEventListener("keydown", e => {
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") go(step + (e.key === "ArrowRight" ? 1 : -1));
});

// ---------------------------------------------------------------- the card on the first page: step 1, again and again
class Peek extends Stage {
  play() {
    if (calm.matches) return this.set(STEPS[0].length - 1, false);
    const first = this.scene(0);
    this.set(0, true);
    for (const a of first.moves) { a.effect.updateTiming({ iterations: Infinity }); a.playbackRate = .8; }
  }
  pause() { this.scenes[0]?.moves.forEach(a => a.pause()); }
}

golderTour.film = {
  length: LENGTH, steps: STEPS.length, starts: STARTS, show, close,
  open(n = 0) { show(STARTS[Math.min(n, STEPS.length - 1)]); go(Math.min(n, STEPS.length - 1)); },
  peek(place) {
    if (!place) { peekStage?.pause(); peekStage?.el.remove(); peekStage = null; return; }
    if (peekStage) return;
    peekStage = new Peek(place, .5);
    if (!box.open) peekStage.play();
  },
};
}
