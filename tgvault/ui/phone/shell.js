"use strict";
// Loaded after app.js on Android: the frame around the files, the tabs, the settings, messages and the back button.

// ---------------------------------------------------------------- small parts for every screen
const KINDS = {
  photo: "jpg jpeg png gif webp bmp heic heif avif tif tiff svg ico dng raw", video: "mp4 m4v mov mkv webm avi 3gp ts mts m2ts flv wmv mpg mpeg",
  audio: "mp3 m4a aac ogg oga opus wav flac wma amr mid midi", pdf: "pdf", sheet: "xlsx xlsm xls ods csv tsv", doc: "docx doc odt rtf pages epub",
  slides: "pptx ppt odp key", text: "txt md log srt vtt ini cfg conf nfo", zip: "zip rar 7z tar gz bz2 xz tgz jar apk iso",
  code: "py js ts jsx tsx json html htm css xml java kt c h cpp cs go rs rb php sh bat ps1 sql yml yaml toml gradle ipynb",
};
const KIND_OF = new Map(Object.entries(KINDS).flatMap(([kind, list]) => list.split(" ").map(e => [e, kind])));

// The kind of a file by its name. The same word is its icon in icons.svg and its colour in theme.css.
function kindOf(name) {
  const dot = name.lastIndexOf(".");
  return KIND_OF.get(dot > 0 ? name.slice(dot + 1).toLowerCase() : "") || "file";
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  svg.setAttribute("class", "i");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "phone/icons.svg#" + name);
  svg.append(use);
  return svg;
}

// The coloured square before a file name. kind: "folder" or what kindOf() says.
function tile(kind) {
  const box = document.createElement("span");
  box.className = "tile";
  box.dataset.kind = kind;
  box.append(icon(kind === "folder" ? "folder-fill" : kind));
  return box;
}

function make(tag, className, content) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (content !== undefined) el.textContent = content;
  return el;
}

// For a place without files: what it is for and what to do next. With a label it has a button.
function emptyState(kind, title, note, label, run) {
  const box = make("div", "empty");
  box.append(tile(kind), make("b", "", title), make("span", "", note || ""));
  if (label) {
    const b = make("button", "", label);
    b.addEventListener("click", run);
    box.append(make("br"), b);
  }
  return box;
}

// Grey rows in the shape of a list, while the list loads.
function loadingRows(count = 8) {
  const box = make("div", "loading");
  box.setAttribute("aria-hidden", "true");
  for (let i = 0; i < count; i++) {
    const row = make("div", "item"), words = make("span", "text"), square = make("span", "tile skel");
    const a = make("i", "skel"), b = make("i", "skel");
    a.style.width = 38 + i * 29 % 40 + "%";
    b.style.width = 18 + i * 17 % 14 + "%";
    words.append(a, b);
    row.append(square, words);
    box.append(row);
  }
  return box;
}

// Like post(), but without drawing the whole page again.
async function quiet(action, body = {}) {
  try {
    const r = await fetch("api/" + action, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await r.json();
  } catch { return {}; }
}

// The page also fills the space behind the status bar and the gesture bar. Java says how high they are: first in the
// address (?top=40&bottom=24), later by calling this. theme.css has them as --top and --bottom.
window.golderInsets = function (top, bottom) {
  document.documentElement.style.setProperty("--top", top + "px");
  document.documentElement.style.setProperty("--bottom", bottom + "px");
};
{
  const at = new URLSearchParams(location.search);
  golderInsets(parseFloat(at.get("top")) || 0, parseFloat(at.get("bottom")) || 0);
}

// Some phones, for example from Tecno, have a system font without bold letters. shell.css then draws them thicker itself.
{
  const pen = document.createElement("canvas").getContext("2d");
  const wide = weight => { pen.font = weight + " 100px system-ui, sans-serif"; return pen.measureText("Golder, My files").width; };
  document.documentElement.classList.toggle("thin", Math.abs(wide(700) - wide(400)) < 1);
}

// ---------------------------------------------------------------- tabs
const TABS = ["files", "photos", "activity", "settings"], tabScroll = {};
let tabNow = "files";
document.body.dataset.tab = tabNow;
for (const t of TABS) {
  if (!$(t)) {                                                      // a part that is not there yet
    const s = make("section");
    s.id = t;
    s.dataset.stage = "ready";
    s.hidden = true;
    document.body.insertBefore(s, $("nav"));
  }
  $(t).classList.add("tab");
}

function showTab(name) {
  if (name === tabNow) return scrollTo({ top: 0, behavior: calm.matches ? "auto" : "smooth" });
  const way = Math.sign(TABS.indexOf(name) - TABS.indexOf(tabNow));
  tabScroll[tabNow] = scrollY;
  setMode("");
  document.body.dataset.tab = tabNow = name;
  scrollTo(0, tabScroll[name] || 0);
  markTab();
  if (name === "settings" && state) renderSettings(state);
  if (name === "activity" && state?.jobs) renderJobs(state.jobs, state);
  movers().forEach(el => arrive(el, `translateX(${20 * way}px)`, 210));
  if (name === "photos") photosShown();
  tellBack();
}

// Puts the light of the drive under the tab that is open.
function markTab() {
  const nav = $("nav");
  for (const b of nav.querySelectorAll("[data-tab]")) b.ariaCurrent = b.dataset.tab === tabNow ? "page" : null;
  const b = nav.querySelector("[aria-current]");
  if (!b?.offsetWidth) return;
  $("nav-light").style.transform = getComputedStyle(nav).flexDirection === "column"
    ? `translateY(${b.offsetTop + b.offsetHeight / 2}px)` : `translateX(${b.offsetLeft + b.offsetWidth / 2}px)`;
  nav.classList.remove("tight");                                    // very large text: only the icons
  nav.classList.toggle("tight", [...nav.querySelectorAll("button > span")].some(s => s.scrollWidth > s.clientWidth + 1));
}
for (const b of $("nav").querySelectorAll("[data-tab]")) {
  b.ariaLabel = b.textContent;
  b.addEventListener("click", () => showTab(b.dataset.tab));
}

// "select": the bottom bar makes room for .actions. "view": something covers the whole screen. "": back to normal.
function setMode(mode) {
  if (mode) document.body.dataset.mode = mode; else delete document.body.dataset.mode;
  tellBack();
}

addEventListener("scroll", () => document.body.classList.toggle("scrolled", scrollY > 4), { passive: true });

// While the keyboard is open the bottom bar would sit on top of it.
let tallest = {};
function typing() {
  tallest[innerWidth] = Math.max(tallest[innerWidth] || 0, innerHeight);
  document.body.classList.toggle("typing", innerHeight < tallest[innerWidth] * .8 && !!document.activeElement?.matches("input, textarea"));
}
addEventListener("resize", () => { typing(); markTab(); });
addEventListener("focusin", typing);
addEventListener("focusout", typing);

// ---------------------------------------------------------------- the arrow: upload and new folder
const choices = [
  { icon: "upload", label: "Upload files", run: () => post("pick", { path: folder }) },
  { icon: "folder-add", label: "New folder", run: async () => {
    const name = await askName("Folder name");
    if (name) { showTabNow("files"); post("mkdir", { path: folder, name }); }
  } },
];
function addChoice(choice) { choices.push(choice); }
function showTabNow(name) { if (tabNow !== name) showTab(name); }

// One line of a sheet: icon, label, a note below it.
function choiceRow({ icon: picture, label, note, run }, sheet) {
  const b = make("button", "choice"), words = make("span", "text");
  words.append(make("span", "", label));
  if (note) words.append(make("small", "", note));
  if (picture) b.append(icon(picture));
  b.append(words);
  b.addEventListener("click", () => { closeSheet(sheet); run(); });
  return b;
}

$("add").addEventListener("click", () => {
  text($("add-title"), "Add to " + (folder === "/" ? "My files" : folder.split("/").pop()));
  $("add-choices").replaceChildren(...choices.map(c => choiceRow(c, $("add-sheet"))));
  openSheet($("add-sheet"));
});

// ---------------------------------------------------------------- drawing
const renderPage = render, plainPost = post;
let lastError = "", offlineSince = 0;

post = function (action, body) { lastError = ""; return plainPost(action, body); };        // the same error twice is shown twice

// An error in one part must not stop the clock of app.js, it asks again only after render() has returned.
render = function (s) {
  if (document.readyState === "loading") return;                    // the scripts after this one are not there yet
  try { drawPage(s); } catch (e) { console.error(e); }
};
addEventListener("DOMContentLoaded", () => { if (state) render(state); });

function drawPage(s) {
  const before = document.body.dataset.stage, entered = before !== s.stage;
  document.body.dataset.stage = s.stage;
  document.body.classList.toggle("demo", !!s.demo);
  useLook(s.prefs);
  if (s.stage !== "ready" && entered) {                             // the next account starts at the top
    filesReset();
    if (tabNow !== "files") showTab("files");
    scrollTo(0, 0);
  }
  $("demo-offer").hidden = !s.demoOffer;
  text($("passphrase-logout"), s.demo ? "Leave the demo" : "Log out");
  text($("opening-say"), s.stage === "opening" ? "Opening your vault" : s.stage !== "connecting" ? "" : s.net === "none" ? "No internet. Golder connects as soon as it is back." : "Connecting to Telegram");
  renderPage(s);
  if (s.stage === "ready") {
    text($("error"), "");                                           // the list may be scrolled away from it
    if (s.error && s.error !== lastError) toast(s.error);
    lastError = s.error;
  }
  if (entered) tourStage(s.stage);
  if (entered && s.stage === "ready") {
    if (!before || isOpening(before)) firstTab(s);
    markTab();
    if (!openingStage(before, s.stage)) arrive($("nav"), "translateY(120%)", 330);
    arrive($(tabNow), "translateY(24px)", 260);
    setTimeout(tellLook, 3000);
  } else if (entered) {
    openingStage(before, s.stage);
    const now = document.querySelector(`main > [data-stage=${s.stage}]`);
    if (now) arrive(now, "translateY(14px)", 260);
  }
  tellBack();
}

// "Open the app on" in the settings counts once, for the start of the app.
let started = false;
function firstTab(s) {
  if (!started && s.prefs?.start === "photos") showTab("photos");
  started = true;
}

renderDrive = function (s) {
  renderFrame(s);
  if (tabNow === "settings") renderSettings(s);
  for (const part of [() => renderFiles(s), () => renderJobs(s.jobs, s), () => typeof renderView === "function" && renderView(s)]) {
    try { part(); } catch (e) { console.error(e); }
  }
};

const used = s => `${s.files.toLocaleString("en")} ${s.files === 1 ? "file" : "files"}, ${size(s.bytes)} in ${s.demo ? "the demo" : "Telegram"}`;

function renderFrame(s) {
  offlineSince = s.online ? 0 : offlineSince || Date.now();
  const offline = offlineSince && Date.now() - offlineSince > 2500;       // a short gap is not worth a message
  text($("strip-text"), offline ? (s.net === "none" ? "No internet connection" : "Offline. Reconnecting to Telegram.") : s.demo ? "Demo. Its files are deleted when you leave." : "");
  $("strip").classList.toggle("off", !!offline);
  $("strip-leave").hidden = !!offline;
  $("strip").hidden = !$("strip-text").textContent;
  document.body.classList.toggle("strip", !$("strip").hidden);

  const n = s.jobCounts || {}, left = (n.waiting || 0) + (n.running || 0) + (n.paused || 0);           // s.jobs has only the newest 200
  const moving = s.jobs.filter(j => ["running", "waiting", "paused"].includes(j.state)), all = s.jobs.filter(j => j.state !== "failed");
  const count = $("nav-count"), number = left > 99 ? "99+" : String(left);
  if (count.textContent !== number) {
    if (left) glide(count, [{ transform: "scale(.5)" }, { transform: "scale(1.2)" }, { transform: "none" }], 260);
    count.textContent = number;
  }
  count.hidden = !left;
  if (n.done > doneBefore) launch();
  doneBefore = n.done ?? 0;
  $("add").classList.toggle("busy", moving.some(j => j.state === "running"));
  const total = all.reduce((n, j) => n + (j.size || 0), 0), done = all.reduce((n, j) => n + (j.state === "done" ? j.size || 0 : Math.min(j.done, j.size || 0)), 0);
  $("add-level").style.transform = `scaleY(${total && moving.length ? Math.max(.06, done / total) : 0})`;
}

// A file has arrived: the arrow flies up, and the next one is there.
let doneBefore = Infinity;
function launch() {
  glide($("add").querySelector(".i"), [{ transform: "none" }, { transform: "translateY(-46px)", offset: .4, easing: "step-end" }, { transform: "translateY(40px)", offset: .42 }, { transform: "none" }], 480, { easing: "ease-in-out" });
}

$("strip-leave").addEventListener("click", () => leaveDemo());

// ---------------------------------------------------------------- settings
// addSetting({ group, label, note, icon, options, get, set }): options [[value, label], ...] make a choice, without them it
// is a switch. With run instead of get and set the row is a button, with run and button: "Clear" it has one at its end
// (off(state) true: it cannot be pressed now), with run and value(state) it shows what is chosen.
// note may be a function of the state. show(state) hides a row.
const GROUPS = ["Appearance", "Files", "Viewing", "Transfers", "Security", "Your files on Telegram", "About", ""];
const settings = [];

function addSetting(s) {
  if (!GROUPS.includes(s.group || "")) GROUPS.splice(GROUPS.indexOf("Your files on Telegram"), 0, s.group);
  settings.push(s);
  $("set-groups").replaceChildren();                                // built when it is looked at
  if (state?.stage === "ready" && tabNow === "settings") renderSettings(state);
}

function settingRow(s) {
  const short = s.options && s.options.length <= 3 && s.options.every(o => o[1].length <= 8);
  const row = make(s.button ? "div" : s.run || (s.options && !short) ? "button" : s.options ? "div" : "label", "item" + (short ? " wide" : "") + (s.danger ? " danger" : ""));
  const words = make("span", "text"), note = make("small");
  words.append(make("span", "", s.label), note);
  if (s.icon && !short) row.append(icon(s.icon));
  row.append(words);
  let draw = () => {};
  if (s.button) {
    const b = make("button", "plain", s.button);
    b.addEventListener("click", () => whileDisabled(b, async () => s.run()));
    row.append(b);
    if (s.off) draw = state => { b.disabled = s.off(state); };
  } else if (s.run) {
    row.addEventListener("click", () => s.run());
    if (s.value) {
      const value = make("span", "value");
      row.append(value, icon("chevron"));
      draw = state => text(value, s.value(state));
    }
  } else if (short) {
    const seg = make("div", "seg");
    seg.role = "radiogroup";
    seg.ariaLabel = s.label;
    seg.append(...s.options.map(([value, label]) => {
      const b = make("button", "", label);
      b.role = "radio";
      b.addEventListener("click", () => { mark(value); s.set(value); });
      return b;
    }));
    const mark = value => [...seg.children].forEach((b, i) => { b.ariaChecked = String(s.options[i][0] === value); });
    row.append(seg);
    draw = state => mark(s.get(state));
  } else if (s.options) {
    const value = make("span", "value");
    row.append(value, icon("chevron"));
    row.addEventListener("click", () => choose1(s));
    draw = state => { const v = s.get(state); text(value, (s.options.find(o => o[0] === v) || ["", ""])[1]); };
  } else {
    const box = make("input", "switch");
    box.type = "checkbox";
    box.role = "switch";
    box.addEventListener("change", () => s.set(box.checked));
    row.append(box);
    draw = state => { if (document.activeElement !== box || !box.matches(":active")) box.checked = !!s.get(state); };
  }
  s.draw = state => {
    const words = typeof s.note === "function" ? s.note(state) : s.note || "";
    text(note, words);
    note.hidden = !words;
    row.hidden = !!s.show && !s.show(state);
    draw(state);
  };
  return row;
}

// The sheet for a setting with more than three choices.
function choose1(s) {
  const now = s.get(state);
  text($("choice-title"), s.label);
  text($("choice-note"), typeof s.note === "function" ? s.note(state) : s.note || "");
  $("choice-options").replaceChildren(...s.options.map(([value, label]) => {
    const b = make("button", "choice"), words = make("span", "text", label);
    b.role = "radio";
    b.ariaChecked = String(value === now);
    b.append(words, icon("check"));
    b.addEventListener("click", () => { for (const o of $("choice-options").children) o.ariaChecked = String(o === b); s.set(value); closeSheet($("choice-sheet"), "ok"); });
    return b;
  }));
  openSheet($("choice-sheet"));
}

function renderSettings(s) {
  if (!$("set-groups").children.length) {
    for (const group of GROUPS) {
      const rows = settings.filter(x => (x.group || "") === group);
      if (!rows.length) continue;
      const card = make("div", "card");
      card.append(...rows.map(settingRow));
      $("set-groups").append(make("h2", "", group), card);
    }
  }
  for (const x of settings) x.draw(s);
  text($("set-account"), s.demo ? "Demo" : s.account || "Your Telegram account");
  text($("set-used"), used(s));
  $("set-online").classList.toggle("off", !s.online);
  text($("set-online").lastElementChild, !s.online ? "Offline, reconnecting" : s.syncing ? "Checking for changes" : s.demo ? "Nothing is sent to Telegram" : "Connected and encrypted");
}

addSetting({ group: "Appearance", label: "Theme", options: [["system", "System"], ["light", "Light"], ["dark", "Dark"]], get: s => s.prefs.theme || "system", set: value => chooseLook("theme", value) });
addSetting({ group: "Appearance", icon: "palette", label: "Colours", value: s => lookName(s.prefs.look), run: () => openLooks() });
addSetting({ group: "Appearance", icon: "moon", label: "Pure black in dark mode", note: "Saves battery on many screens", show: s => s.prefs.theme !== "light", get: s => s.prefs.black, set: on => chooseLook("black", on) });
addSetting({ group: "Appearance", label: "Open the app on", options: [["files", "Files"], ["photos", "Photos"]], get: s => s.prefs.start || "files", set: value => { state.prefs.start = value; quiet("pref", { name: "start", value }); } });
addSetting({ group: "Appearance", icon: "play", label: "Opening animation", get: s => s.prefs.opening !== false, set: on => chooseLook("opening", on) });
addSetting({ group: "Your files on Telegram", icon: "retry", label: "Refresh file list", note: s => s.syncing ? "Checking for changes" : "Load changes made on another device",
  run: async () => { const r = await post("refresh"); if (!r.error) toast("Checking for changes"); } });
addSetting({ group: "Your files on Telegram", icon: "trash", label: "Clean up leftover data", note: "Parts of uploads that never finished", run: () => $("cleanup").click() });
addSetting({ group: "About", icon: "help", label: "Help", run: () => openSheet($("help")) });
addSetting({ group: "About", icon: "computer", label: "Golder for your computer", note: "The same files on Windows and Mac", run: () => openSheet($("pc-sheet")) });
for (const id of ["pc-share", "pc-open"]) $(id).addEventListener("click", () => { closeSheet($("pc-sheet")); post(id.replace("-", "_")); });
addSetting({ group: "About", icon: "shield", label: "Privacy policy", run: () => document.querySelector("[data-stage=setup] a[href*=PRIVACY]").click() });
addSetting({ group: "", icon: "logout", label: "Leave the demo", danger: true, show: s => s.demo, run: () => leaveDemo() });
addSetting({ group: "", icon: "logout", label: "Log out", danger: true, show: s => !s.demo, run: async () => {
  if (await ask("Log out of Telegram on this phone? Your files stay in your account.", "Log out")) post("logout");
} });

// ---------------------------------------------------------------- questions
for (const id of ["ask", "help"]) $(id).classList.add("sheet");
const plainAsk = ask;
ask = function (question, yes, no) {
  $("ask-yes").classList.toggle("danger", /^(Delete|Log out|Leave|Remove|Replace)/.test(yes));
  return plainAsk(question, yes, no);
};

function askName(label, value = "") {
  text($("name-label"), label);
  $("name-input").value = value;
  openSheet($("name-ask"));
  $("name-input").focus();
  $("name-input").setSelectionRange(0, value.lastIndexOf(".") > 0 ? value.lastIndexOf(".") : value.length);
  return new Promise(done => $("name-ask").addEventListener("close", () => done($("name-ask").returnValue === "ok" ? $("name-input").value.trim() : ""), { once: true }));
}
$("name-no").addEventListener("click", () => closeSheet($("name-ask")));

$("demo-start").addEventListener("click", e => whileDisabled(e.target, () => post("demo")));
async function leaveDemo() {
  if (await ask("Leave the demo? The files in it are deleted.", "Leave")) post("logout");
}
$("menu-open")?.addEventListener("click", () => showTab("settings"));

// ---------------------------------------------------------------- the back button
// Newest first. Each step gets `only`: true asks whether it has something to go back to, without doing it.
const backSteps = [only => {
  if (tabNow === "files") return false;
  if (!only) showTab("files");
  return true;
}];
const topDialog = () => document.activeElement?.closest("dialog[open]") || [...document.querySelectorAll("dialog[open]")].pop();

// Android's back button. Returns false when there is nothing left to go back to.
window.golderBack = function () {
  const open = topDialog();
  if (open) {                                                       // a dialog that wants to close itself stops "cancel"
    if (open.dispatchEvent(new Event("cancel", { cancelable: true }))) closeSheet(open);
    return true;
  }
  const done = !!state && state.stage === "ready" && backSteps.some(step => step(false));
  tellBack();
  return done;
};

// Android shows its own animation for leaving the app, but only if it knows before that there is nothing to go back to.
let toldBack = null;
function tellBack() {
  const on = !!topDialog() || (!!state && state.stage === "ready" && backSteps.some(step => step(true)));
  if (on === toldBack) return;
  toldBack = on;
  quiet("back", { on });
}
document.addEventListener("close", () => setTimeout(tellBack), true);
document.addEventListener("click", () => setTimeout(tellBack));
