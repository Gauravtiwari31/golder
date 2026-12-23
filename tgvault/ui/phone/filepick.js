"use strict";
// Several files at once: selecting, moving to a folder, deleting, favourites, and the progress of long work.
let picked = null;                                  // Map of key -> entry while files are being selected
const keyOf = e => e.id || e.path;
const itemsOf = entries => entries.map(e => ({ path: e.path, id: e.id || "" }));

// ---------------------------------------------------------------- selecting
function pick(e) {
  if (!picked) {
    picked = new Map();
    setMode("select");
  }
  if (!picked.delete(keyOf(e))) picked.set(keyOf(e), e);
  if (!picked.size) return endPicking();
  drawPicked();
}

function endPicking() {
  if (!picked) return;
  picked = null;
  if (document.body.dataset.mode === "select") setMode("");
  drawPicked();
}

const selectable = () => tabNow === "photos" ? photos : listing;

function drawPicked() {
  $("picked-bar").hidden = $("picked-do").hidden = !picked;
  for (const list of longLists) list.draw();
  if (!picked) return;
  const entries = [...picked.values()], files = entries.reduce((n, e) => n + (e.dir ? e.count : 1), 0), dirs = entries.filter(e => e.dir).length;
  text($("picked-count"), `${entries.length.toLocaleString("en")} selected`);
  text($("picked-size"), `${dirs ? `${many(files, "file")}, ` : ""}${size(entries.reduce((n, e) => n + e.size, 0))}`);
  const all = entries.length >= selectable().length, fav = entries.every(e => e.dir || e.fav) && dirs < entries.length;
  $("picked-all").ariaLabel = all ? "Select none" : "Select all";
  for (const b of $("picked-do").children) {
    const what = b.dataset.doPicked;
    if (what === "share") b.disabled = dirs > 0;
    if (what === "fav") {
      b.disabled = dirs === entries.length;
      b.dataset.on = fav ? "yes" : "";
      b.querySelector("use").setAttribute("href", "phone/icons.svg#" + (fav ? "star-fill" : "star"));
      b.ariaLabel = fav ? "Remove from favourites" : "Add to favourites";
    }
  }
}

// Files that are gone after a refresh cannot stay selected.
function keepPicked(entries) {
  if (!picked) return;
  const there = new Map(entries.map(e => [keyOf(e), e]));
  for (const key of picked.keys()) there.has(key) ? picked.set(key, there.get(key)) : picked.delete(key);
  if (picked.size) drawPicked(); else endPicking();
}

$("picked-end").addEventListener("click", endPicking);
$("picked-all").addEventListener("click", () => {
  const all = selectable();
  if (picked.size >= all.length) return endPicking();
  picked = new Map(all.map(e => [keyOf(e), e]));
  drawPicked();
});
$("picked-do").addEventListener("click", ev => {
  const b = ev.target.closest("button");
  if (!b || !picked) return;
  const entries = [...picked.values()], what = b.dataset.doPicked;
  if (what === "move") moveFiles(entries);
  if (what === "remove") removeFiles(entries);
  if (what === "save" || what === "share") { endPicking(); fetchFiles(entries, what === "save" ? "down" : "share"); }
  if (what === "fav") { const on = !b.dataset.on; endPicking(); setFavourite(entries.filter(e => !e.dir), on); }
});
backSteps.unshift(only => {
  if (!picked) return false;
  if (!only) endPicking();
  return true;
});

// ---------------------------------------------------------------- what can be done with them
async function fetchFiles(entries, kind) {
  const r = entries.length === 1 ? await post("fetch", { path: entries[0].path, kind }) : await post("fetch_many", { paths: entries.map(e => e.path), kind });
  if (!r.error && kind === "down") toast(entries.length === 1 ? `Saving ${entries[0].name}` : `Saving ${described(entries)}`, "Show", () => showTabNow("activity"));
}

async function setFavourite(entries, on) {
  for (const e of entries) e.fav = on;
  for (const list of longLists) list.draw();
  toast(on ? `Added to favourites` : "Removed from favourites");
  await quiet("favourite", { ids: entries.map(e => e.id), on });
  if (place.kind === "fav") reload();
}

function described(entries) {
  const dirs = entries.filter(e => e.dir).length, files = entries.length - dirs;
  return [dirs && many(dirs, "folder"), files && many(files, "file")].filter(Boolean).join(" and ");
}

async function removeFiles(entries) {
  const [e] = entries, inside = entries.reduce((n, x) => n + (x.dir ? x.count : 0), 0), bytes = size(entries.reduce((n, x) => n + x.size, 0));
  const what = entries.length > 1 ? described(entries) + (inside ? `, ${many(inside + entries.filter(x => !x.dir).length, "file")} in all` : "") + ` (${bytes})`
    : !e.dir ? `"${e.name}"` : e.count ? `the folder "${e.name}" and the ${many(e.count, "file")} in it (${bytes})` : `the empty folder "${e.name}"`;
  const last = typeof everyCopy === "function" && everyCopy(entries);
  if (!await ask(`Delete ${what}?${last ? ` You selected every copy of ${many(last, "file")}, so nothing is left of ${last === 1 ? "it" : "them"}.` : ""}\n\nThis also deletes ${entries.length > 1 || e.dir ? "them" : "it"} on your other devices. It cannot be undone.`, "Delete")) return false;
  endPicking();
  post("remove_many", { items: itemsOf(entries) });
  return true;                                      // an open viewer closes then
}

// ---------------------------------------------------------------- moving
let moverPath = "/", moverItems = [];

async function moveFiles(entries) {
  moverItems = entries;
  text($("mover-title"), `Move ${entries.length === 1 ? entries[0].name : described(entries)}`);
  const [e] = entries, up = e.path.slice(0, e.path.lastIndexOf("/")) || "/";
  if (await showMover(up, true)) openSheet($("mover"));
}

// start: the files are here already, so without a folder to go into it begins one higher.
async function showMover(path, start) {
  const r = await quiet("folders", { path });
  if (!r.items) return false;
  if (start && r.path !== "/" && !r.items.some(d => !moverItems.some(e => e.path === d.path))) return showMover(r.path.slice(0, r.path.lastIndexOf("/")) || "/", true);
  moverPath = r.path;
  $("mover-up").hidden = moverPath === "/";
  text($("mover-folder"), moverPath === "/" ? "My files" : moverPath.split("/").pop());
  const inside = moverItems.filter(e => e.dir).map(e => e.path);
  const rows = sorted(r.items, "name").map(d => {
    const b = make("button", "item"), words = make("span", "text"), itself = inside.includes(d.path);
    words.append(make("span", "", d.name), make("small", "", itself ? "This folder is being moved" : d.count ? many(d.count, "file") : "Empty"));
    b.append(tile("folder"), words, ...(itself ? [] : [icon("chevron")]));
    b.disabled = itself;
    b.addEventListener("click", () => showMover(d.path));
    return b;
  });
  const here = moverItems.every(e => (e.path.slice(0, e.path.lastIndexOf("/")) || "/") === moverPath);
  const none = make("p", "empty", here ? "No folders in here. Make a new one with the button above." : "No folders in here. Move the files here, or make a new folder with the button above.");
  $("mover-list").replaceChildren(...(rows.length ? rows : [none]));
  $("mover-list").scrollTop = 0;
  $("mover-yes").disabled = here;
  return true;
}

$("mover-up").addEventListener("click", () => showMover(moverPath.slice(0, moverPath.lastIndexOf("/")) || "/"));
$("mover-no").addEventListener("click", () => closeSheet($("mover")));
$("mover-new").addEventListener("click", async () => {
  const name = await askName("Folder name");
  if (!name) return;
  const r = await post("mkdir", { path: moverPath, name });
  if (r.path) showMover(r.path);
});
$("mover").addEventListener("cancel", ev => {       // the back button goes up first, then closes
  if (moverPath === "/") return;
  ev.preventDefault();
  $("mover-up").click();
});
$("mover-yes").addEventListener("click", async () => {
  const body = { items: itemsOf(moverItems), to: moverPath };
  closeSheet($("mover"));
  let r = await post("move", body);
  if (r.clashes) {
    const where = moverPath === "/" ? "My files" : moverPath.split("/").pop(), one = r.clashes.length === 1, list = r.clashes.slice(0, 4).join("\n") + (r.clashes.length > 4 ? `\nand ${r.clashes.length - 4} more` : "");
    text($("clash-title"), one ? `${where} already has something with this name` : `${where} already has ${r.clashes.length} of these names`);
    text($("clash-text"), list);
    $("clash-merge").hidden = !r.folders;
    text($("clash-merge"), r.folders === r.clashes.length ? (one ? "Put both folders together" : "Put these folders together") : "Put folders together, keep all files");
    text($("clash-both"), one ? "Keep both, with a number in the name" : "Keep all, with a number in the name");
    text($("clash-skip"), r.count === r.clashes.length ? "Do not move" : r.count === r.clashes.length + 1 ? "Move only the other one" : `Move only the other ${r.count - r.clashes.length}`);
    openSheet($("clash"));
    const clash = await new Promise(done => $("clash").addEventListener("close", () => done($("clash").returnValue), { once: true }));
    if (!clash || (clash === "skip" && r.count === r.clashes.length)) return;
    r = await post("move", { ...body, clash });
  }
  if (!r.error) endPicking();
});

// ---------------------------------------------------------------- the progress of a long move or delete
let toldWork;
function renderWork(w) {
  const running = !!w && !w.finished;
  $("work").hidden = !running;
  toldWork ??= w?.finished ? w.id : "";             // finished before this page was opened
  if (running) {
    text($("work-text"), w.stopped ? "Stopping" : `${{ move: "Moving", delete: "Deleting", rename: "Renaming" }[w.verb]} ${w.done.toLocaleString("en")} of ${w.total.toLocaleString("en")}`);
    $("work-bar").max = w.total;
    $("work-bar").value = w.done;
    $("work-stop").disabled = w.stopped;
  }
  if (!w?.finished || w.id === toldWork) return;
  toldWork = w.id;
  const did = { move: "Moved", delete: "Deleted", rename: "Renamed" }[w.verb];
  if (w.failed) toast(`${many(w.failed, "item")} could not be ${did.toLowerCase()}. ${w.error}`);
  else if (w.stopped && w.done < w.total) toast(`Stopped. ${did} ${w.done.toLocaleString("en")} of ${w.total.toLocaleString("en")} files.`);
  else if (w.verb !== "rename") toast(`${did} ${many(w.total, "file")}`);
}
$("work-stop").addEventListener("click", () => post("stop_work"));
