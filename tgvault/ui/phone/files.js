"use strict";
// The file list: folders, search, types, sorting, and what can be done with one file.
let folder = "/";                                   // where uploads go. shell.js reads it too
let place = home(), trail = [];                     // what is shown now, and the way back to where it came from
let found = { items: [] }, listing = [];              // the answer for `place`, and its files in the order of the screen
let listed = null, asking = 0;

function home() { return { kind: "folder", path: "/", filter: "all", scope: "all" }; }
const everywhere = p => p.kind === "all" || (p.kind === "folder" && p.filter !== "all" && p.scope === "all");

// The screens of the first tab. ask: how the app reads them. nothing: icon, title and text when they are empty.
const PLACES = {
  folder: {
    title: p => everywhere(p) ? kindTitle(p.filter) : p.path === "/" ? "My files" : p.path.split("/").pop(),
    ask: p => everywhere(p) ? ["everywhere", { kinds: [p.filter] }] : ["list", { path: p.path }],
    nothing: p => p.filter !== "all" ? nothingOf(p)
      : p.path === "/" ? ["upload", "No files yet", "Tap the arrow below to upload from this phone. Files you copy to the Golder drive on your computer appear here too."]
        : ["folder", "This folder is empty", "Tap the arrow below to upload files to it, or move files here."],
  },
  search: {
    title: () => "Search",
    ask: p => p.text ? ["search", { text: p.text, kind: p.filter }] : ["marked", { which: "recent" }],
    nothing: p => p.text ? ["search", "Nothing found", p.filter === "all" ? "Try a shorter word or another part of the name." : "Try another type above, or a shorter word."]
      : ["search", "Search all files", "Type a part of a name. Files in all folders are searched."],
  },
  recent: { title: () => "Recent", ask: () => ["marked", { which: "recent" }], fixed: "Last opened first",
    nothing: p => p.filter !== "all" ? nothingOf(p) : ["clock", "Nothing opened yet", "Files you open on this phone are listed here."] },
  fav: { title: () => "Favourites", ask: () => ["marked", { which: "fav" }],
    nothing: p => p.filter !== "all" ? nothingOf(p) : ["star", "No favourites yet", "Hold a file and tap Favourite. It is then listed here, wherever it is stored."] },
  all: { title: p => kindTitle(p.filter), ask: p => ["everywhere", { kinds: p.filter === "all" ? [] : [p.filter] }], nothing: p => nothingOf(p) },
  // filespace.js adds "space" and "same"
};
const kindTitle = kind => kind === "all" ? "All files" : kind === "other" ? "Other files" : KIND_NAMES[kind];
const nothingOf = p => ["filter", `No ${kindTitle(p.filter).toLowerCase()} here`, everywhere(p) ? "There are none in any folder."
  : p.kind === "folder" ? "Tap All folders to look everywhere, or All to see the other files in this folder." : "Tap All above to see the other files."];

// ---------------------------------------------------------------- choices that are remembered
const chosenNow = {};                               // state.prefs can be a second old
const pref = (name, otherwise) => chosenNow[name] ?? state?.prefs?.[name] ?? otherwise;
function setPref(name, value) { chosenNow[name] = value; post("pref", { name, value }); }

const cellSize = () => ["small", "large"].includes(pref("cells")) ? pref("cells") : "medium";
const order = () => place.order || (ORDERS[pref("order")] ? pref("order") : "name");

// ---------------------------------------------------------------- going from place to place
function go(to) {
  if (typeof to === "string") to = { kind: "folder", path: to, filter: "all", scope: "here" };
  trail.push({ place, top: scrollY });
  return enter(to, "in", 0);
}

function back() {
  const last = trail.pop();
  if (last) return enter(last.place, "out", last.top);
  if (place.kind !== "folder") return enter(home(), "out", 0);
  if (place.filter !== "all" && place.path === "/") return setFilter("all");
  const up = place.path.slice(0, place.path.lastIndexOf("/")) || "/";
  return enter(up === "/" ? home() : { kind: "folder", path: up, filter: "all", scope: "here" }, "out", 0);
}

async function enter(to, way, top) {
  const mine = ++asking;
  endPicking();
  place = to;
  if (to.kind === "folder") folder = to.path;
  drawHead();
  await moveTo(way, async () => {
    const r = await waitFor($("list"), [$("space"), $("nothing")], read(to));
    if (mine !== asking) return;
    if (r) above(to, r);
    found = r || { items: [], failed: true };         // never the files of the last place under the new title
    drawFiles();
    scrollTo(0, top);
  });
}

// Grey rows take the place of a list that needs longer than a moment. What was there before has faded away by then.
async function waitFor(list, others, work) {
  let rows = null;
  const timer = setTimeout(() => {
    for (const box of [list, ...others]) box.hidden = true;
    list.before(rows = loadingRows());
    scrollTo(0, 0);
  }, 100);
  try { return await work; } finally {
    clearTimeout(timer);
    rows?.remove();
    list.hidden = false;                            // drawing decides about the others
  }
}

async function read(p) {
  const r = await quiet(...PLACES[p.kind].ask(p));
  return r.error || !(r.items || r.kinds) ? null : r;
}

// When a folder was deleted on another device, the server sends the one above it.
function above(p, r) {
  if (!r.path || r.path === p.path) return;
  Object.assign(p, { path: r.path, scope: r.path === "/" ? "all" : "here" });
  folder = r.path;
  if (trail.at(-1)?.place.path === r.path) trail.pop();
}

// Reads the same place again. The rows on the screen stay where they are.
async function reload(top) {
  const mine = asking, p = place, r = await read(p);
  if (mine !== asking || p !== place || !r) return;
  above(p, r);
  found = r;
  drawFiles();
  if (top !== undefined) scrollTo(0, top);
}

// Shows a file or folder in the folder it is in. Other parts of the app may call this.
async function showInFolder(e) {
  showTabNow("files");
  await go(e.path.slice(0, e.path.lastIndexOf("/")) || "/");
  const el = fileList.scrollTo(e.id || e.path);
  el?.classList.add("flash");
  setTimeout(() => el?.classList.remove("flash"), 1300);
}

// ---------------------------------------------------------------- drawing
function filesReset() {                             // the next account starts at the top
  asking++;
  endPicking();
  place = home();
  trail = [];
  folder = "/";
  found = { items: [] };
  listed = null;
  forgetPictures();
  if (typeof photosReset === "function") photosReset();
  drawHead();
  drawFiles();
}

function renderFiles(s) {
  if (document.readyState === "loading") return;                            // the scripts after this one are not there yet
  if (picked && document.body.dataset.mode !== "select") endPicking();      // another part opened another tab
  const now = `${s.rev} ${s.syncing && !s.files}`;
  if (listed !== now) {
    listed = now;
    reload();
    if (typeof photosChanged === "function") photosChanged();
  }
  renderWork(s.work);
}

function drawHead() {
  const p = place, searching = p.kind === "search", first = p.kind === "folder" && p.path === "/";
  $("up").hidden = first && p.filter === "all" && !trail.length;
  text($("folder"), PLACES[p.kind].title(p));
  $("folder").hidden = searching;
  $("search").hidden = !searching;
  if (searching && $("search").value.trim() !== p.text) $("search").value = p.text;
  $("search-open").hidden = searching;
  $("quick").hidden = !first || p.filter !== "all";
  $("kinds").hidden = p.kind === "space" || p.kind === "same";
  for (const b of $("kinds").children) b.ariaPressed = String(b.dataset.kind === p.filter);
  $("scope").hidden = p.kind !== "folder" || p.filter === "all" || first;
  for (const b of $("scope").children) b.ariaChecked = String(b.dataset.scope === p.scope);
  const grid = pref("grid", false);
  $("look").hidden = p.kind === "space";
  $("look").ariaLabel = grid ? "Show as list" : "Show as grid";
  $("look").querySelector("use").setAttribute("href", "phone/icons.svg#" + (grid ? "list" : "grid"));
  $("tools").hidden = p.kind === "space" || p.kind === "same";
  const fixed = PLACES[p.kind].fixed || (searching && !p.text && "Last opened first");
  $("order").disabled = !!fixed;
  text($("order").lastElementChild, fixed || ORDERS[order()][1]);
}

function drawFiles() {
  const p = place, special = PLACES[p.kind];
  drawHead();
  $("space").hidden = p.kind !== "space";
  $("list").classList.toggle("dense", pref("rows") === "compact");
  if (found.failed) $("tools").hidden = true;
  if (found.failed) {
    $("space").hidden = true;
    fileList.show([{ items: listing = [] }], false);
    return drawNothing($("nothing"), true, () => ["folder", "This could not be loaded", "Pull down to try again."]);
  }
  if (special.draw) { special.draw(p, found); return keepPicked(listing); }
  const kept = p.filter === "all" ? found.items : found.items.filter(e => e.kind === p.filter);
  listing = $("order").disabled ? kept : sorted(kept, order());
  fileList.show([{ items: listing }], pref("grid", false));
  text($("count"), counted(listing, found.total));
  drawNothing($("nothing"), !listing.length, () => special.nothing(p));
  if (tabNow === "files") keepPicked(listing);
}

function counted(entries, total) {
  if (total > entries.length) return `First ${entries.length.toLocaleString("en")} of ${total.toLocaleString("en")}`;
  const dirs = entries.filter(e => e.dir).length, files = entries.length - dirs;
  return [dirs && many(dirs, "folder"), files && many(files, "file")].filter(Boolean).join(", ");
}
const many = (n, word) => `${n.toLocaleString("en")} ${word}${n === 1 ? "" : "s"}`;

// what(): [icon, title, text]
function drawNothing(box, empty, what) {
  const loading = empty && state?.syncing && !state.files;
  const now = !empty ? "" : loading ? "loading" : what().join("|");
  box.hidden = !empty;
  if (box.dataset.now === now) return;
  box.dataset.now = now;
  box.classList.toggle("empty", !loading);
  box.ariaLabel = loading ? "Loading your files" : null;
  if (loading) return box.replaceChildren(loadingRows());
  if (!empty) return;
  const [picture, title, words] = what(), square = make("span", "tile");
  square.append(icon(picture));
  box.replaceChildren(square, make("b", "", title), make("span", "", words));
}

// ---------------------------------------------------------------- one row or cell
const thisYear = new Date().getFullYear();
const dayOf = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" }), dateOf = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
const timeOf = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

function dated(time) {
  const d = new Date(time * 1000);
  return d.toDateString() === new Date().toDateString() ? timeOf.format(d) : (d.getFullYear() === thisYear ? dayOf : dateOf).format(d);
}

const folderOf = e => e.path.slice(1, -e.name.length - 1) || "My files";

function fileRow(e, grid) {
  const row = make("div", grid ? "" : "file"), main = make("button", grid ? "cell" : "item"), sq = square(e);
  row.role = "listitem";
  if (e.kind === "video") {
    const badge = make("span", "badge");
    badge.append(icon("play"));
    sq.append(badge);
  }
  if (grid) {
    if (e.fav) { const star = make("span", "badge star"); star.append(icon("star-fill")); sq.append(star); }
    main.append(sq, make("span", "name", e.name));
    main.ariaLabel = `${e.name}, ${e.dir ? "folder" : size(e.size)}`;
    row.append(main);
    return row;
  }
  const words = make("span", "text"), small = make("small"), more = make("button", "icon more");
  if (e.fav) small.append(icon("star-fill"));
  const info = e.dir ? [e.count ? many(e.count, "file") : "Empty", e.count ? size(e.size) : ""] : [size(e.size), e.time ? dated(e.time) : ""];
  if (e.id && (place.kind !== "folder" || everywhere(place)) || e.dir && place.kind === "search") info.push(folderOf(e));
  small.append(make("span", "", info.filter(Boolean).join(" \u00b7 ")));
  words.append(make("span", "", e.name), small);
  main.append(sq, words);
  more.ariaLabel = "More for " + e.name;
  more.append(icon("more"));
  row.append(main, more);
  return row;
}

function paintRow(el, e) {
  const on = !!picked?.has(keyOf(e)), main = el.firstElementChild;
  el.classList.toggle("on", on);
  main.ariaPressed = picked ? String(on) : null;
  if (picked && !main.querySelector(".tick")) {
    const tick = make("span", "tick");
    tick.append(icon("check"));
    main.append(tick);
  }
}

const fileList = new LongList($("list"), { make: fileRow, paint: paintRow });

// A tap opens, a long press selects. The same for the photos.
function hands(list, open) {
  let timer = 0, held = false, x = 0, y = 0;
  const entryOf = target => { let el = target; while (el && el.parentNode !== list.box) el = el.parentNode; return el?.entry; };
  const stop = () => clearTimeout(timer);
  list.box.addEventListener("pointerdown", ev => {
    const e = entryOf(ev.target);
    stop();
    held = false;
    if (!e || !ev.isPrimary || ev.button || ev.target.closest(".more")) return;
    [x, y] = [ev.clientX, ev.clientY];
    timer = setTimeout(() => { held = true; pick(e); }, 420);
  });
  list.box.addEventListener("pointermove", ev => { if (Math.hypot(ev.clientX - x, ev.clientY - y) > 10) stop(); });
  for (const type of ["pointerup", "pointercancel"]) list.box.addEventListener(type, stop);
  list.box.addEventListener("contextmenu", ev => ev.preventDefault());
  list.box.addEventListener("click", ev => {
    const e = entryOf(ev.target);
    if (held || !e) { held = false; return; }
    if (picked) pick(e);
    else if (ev.target.closest(".more")) openMenu(e);
    else open(e, ev.target.closest("button")?.querySelector(".tile"));
  });
}
hands(fileList, openEntry);

function openEntry(e, el, entries = listing) {
  if (e.dir) return go(e.path);
  if (!openFile(e, entries.filter(x => !x.dir), el)) return openMenu(e);
  quiet("opened", { id: e.id });
}

// ---------------------------------------------------------------- what can be done with one file
function openMenu(e) {
  const add = (picture, label, run, note) => rows.push(choiceRow({ icon: picture, label, run, note }, $("sheet")));
  const rows = [], here = place.kind === "folder" && !everywhere(place) && tabNow === "files";
  $("sheet-tile").replaceChildren(square(e));
  text($("sheet-name"), e.name);
  text($("sheet-info"), (e.dir ? [e.count ? many(e.count, "file") : "Empty folder", e.count ? size(e.size) : ""]
    : [size(e.size), e.time ? new Date(e.time * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : ""]).concat(here ? [] : [folderOf(e)]).filter(Boolean).join(" \u00b7 "));
  if (e.dir) add("folder", "Open", () => { showTabNow("files"); go(e.path); });
  else {
    if (canView(e.name)) add("eye", "Open", () => openEntry(e));
    add("open-in", "Open with another app", () => { quiet("opened", { id: e.id }); post("fetch", { path: e.path, kind: "open" }); });
  }
  add("download", "Save to phone", () => fetchFiles([e], "down"), e.dir ? "The whole folder, in Download/Golder" : "In Download/Golder");
  if (!e.dir) {
    add("share", "Share", () => fetchFiles([e], "share"));
    add(e.fav ? "star-fill" : "star", e.fav ? "Remove from favourites" : "Add to favourites", () => setFavourite([e], !e.fav));
  }
  add("move", "Move", () => moveFiles([e]));
  add("edit", "Rename", () => rename(e));
  if (!here) add("folder", "Show in its folder", () => showInFolder(e));
  add("select-all", "Select", () => pick(e));
  add("trash", "Delete", () => removeFiles([e]));
  rows.at(-1).classList.add("danger");
  $("sheet-do").replaceChildren(...rows);
  openSheet($("sheet"));
  fetchPictures();
}

async function rename(e) {
  const name = await askName("New name", e.name);
  if (name && name !== e.name) post("rename", { path: e.path, name });
}

// ---------------------------------------------------------------- the controls above the list
$("up").addEventListener("click", () => golderBack());
$("look").addEventListener("click", () => { setPref("grid", !pref("grid", false)); drawFiles(); });
for (const b of $("quick").children) b.addEventListener("click", () => go({ kind: b.dataset.go, filter: "all" }));

for (const [kind, label] of Object.entries(KIND_NAMES)) {
  const b = make("button", "chip", label);
  b.dataset.kind = kind;
  b.addEventListener("click", () => setFilter(kind === place.filter ? "all" : kind));
  $("kinds").append(b);
}
function setFilter(kind) {
  place.filter = kind;
  drawHead();
  return moveList(() => reload(0));
}
for (const b of $("scope").children) b.addEventListener("click", () => { place.scope = b.dataset.scope; drawHead(); moveList(() => reload(0)); });

// Only the list changes, what is above it stays.
async function moveList(change) {
  endPicking();
  await change();
  glide($("list"), [{ opacity: 0 }, { opacity: 1 }], 150);
}

$("order").addEventListener("click", () => {
  const rows = new Map();
  for (const [key, [name, label]] of Object.entries(ORDERS)) {
    if (!rows.has(name)) {
      const row = make("div"), seg = make("div", "seg");
      seg.role = "radiogroup";
      seg.ariaLabel = name;
      row.append(make("b", "", name), seg);
      rows.set(name, row);
    }
    const b = make("button", "", label.replace("Type, ", "").replace(" first", ""));
    b.role = "radio";
    b.ariaLabel = label;
    b.ariaChecked = String(key === order());
    b.addEventListener("click", () => { delete place.order; setPref("order", key); closeSheet($("orders")); moveList(() => { drawFiles(); scrollTo(0, 0); }); });
    rows.get(name).lastElementChild.append(b);
  }
  $("orders-list").replaceChildren(...rows.values());
  openSheet($("orders"));
});

let typed = 0;
$("search-open").addEventListener("click", () => { go({ kind: "search", text: "", filter: "all" }); $("search").focus(); });
$("search").addEventListener("input", () => {
  if (place.kind !== "search") return;
  place.text = $("search").value.trim();
  clearTimeout(typed);
  typed = setTimeout(() => { if (place.kind === "search") reload(0); }, 220);
});
$("search").addEventListener("keydown", ev => { if (ev.key === "Enter") $("search").blur(); });

backSteps.unshift(only => {
  if (tabNow !== "files" || (place.kind === "folder" && place.path === "/" && place.filter === "all" && !trail.length)) return false;
  if (!only) back();
  return true;
});

// ---------------------------------------------------------------- pull down to refresh
{
  let start = null, pulled = 0;
  const box = $("pull"), put = y => { box.style.transform = `translateY(${y}px)`; box.style.opacity = Math.min(1, y / 60); };
  addEventListener("touchstart", ev => {
    const on = ev.target.closest?.("#files, #photos");
    start = on && ev.touches.length === 1 && scrollY <= 0 && !picked && !ev.target.closest("#kinds") ? [ev.touches[0].clientX, ev.touches[0].clientY] : null;
    pulled = 0;
  }, { passive: true });
  addEventListener("touchmove", ev => {
    if (!start) return;
    const dx = ev.touches[0].clientX - start[0], dy = ev.touches[0].clientY - start[1];
    if (scrollY > 0 || (!pulled && (dy < 0 || Math.abs(dx) > dy + 6))) { if (pulled) put(0); start = null; return; }
    if (dy < 12) return;
    pulled = 90 * (1 - Math.exp(-(dy - 12) / 130));             // it gets heavier the further it is pulled
    box.classList.remove("wait");
    put(pulled);
  }, { passive: true });
  const end = async () => {
    if (!start || !pulled) return;
    const enough = pulled > 56;
    start = null;
    box.classList.add("wait");
    if (enough) {
      put(56);
      const [r] = await Promise.all([post("refresh"), new Promise(done => setTimeout(done, 700))]);      // long enough to be seen
      for (let i = 0; i < 40 && !r.error && state.syncing; i++) await new Promise(done => setTimeout(done, 250));
    }
    put(0);
  };
  addEventListener("touchend", end, { passive: true });
  addEventListener("touchcancel", end, { passive: true });
}
