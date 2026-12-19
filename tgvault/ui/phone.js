"use strict";
// Loaded after app.js on Android. Replaces the drive screen with a file browser.
let folder = "/", listed = null, chosen = null, searching = "", items = [];

renderDrive = function (s) {
  const used = `${s.files.toLocaleString("en")} ${s.files === 1 ? "file" : "files"}, ${size(s.bytes)} stored in Telegram`;
  text($("status"), !s.online ? "Offline. Reconnecting to Telegram."
    : s.syncing && !s.files ? "Loading your files" : s.syncing ? used + ". Checking for changes" : used);
  text($("menu-info"), used);
  text($("limit-now"), `Daily upload limit: ${s.limit ? s.limit + " GB" : "none"}`);
  renderJobs(s.jobs);
  if (s.pausedUntil && s.jobs.some(j => j.kind === "up" && j.state === "waiting")) {
    text($("jobs-title"), `Daily limit reached. Uploads continue after ${new Date(s.pausedUntil * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })}.`);
  }
  const now = JSON.stringify([folder, searching, s.rev, s.syncing]);
  if (listed !== now) { listed = now; loadList(); }
};

async function loadList() {
  const asked = searching;
  const r = await quiet(asked ? "search" : "list", asked ? { text: asked } : { path: folder });
  if (!r.items || asked !== searching) return;
  if (r.path) folder = r.path;
  items = r.items;
  $("up").hidden = folder === "/" && !searching;
  text($("folder"), searching ? "Search results" : folder === "/" ? "My files" : folder.split("/").pop());
  $("list").replaceChildren(...items.map(entry));
  $("nothing").hidden = items.length > 0 || (state.syncing && !state.files);
  text($("nothing"), searching ? "Nothing found." : folder === "/" ? "No files yet. Upload one from this phone, or copy one to the Golder drive on your computer." : "This folder is empty.");
}

// Like post(), but without drawing the whole page again.
async function quiet(action, body) {
  try {
    const r = await fetch("api/" + action, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return await r.json();
  } catch { return {}; }
}

function entry(e) {
  const li = document.createElement("li"), b = document.createElement("button");
  const kind = document.createElement("i"), box = document.createElement("div");
  const name = document.createElement("span"), small = document.createElement("small");
  kind.className = e.dir ? "kind dir" : "kind";
  kind.style.fontStyle = "normal";
  const ext = e.name.includes(".") ? e.name.split(".").pop() : "";
  if (!e.dir) kind.textContent = ext && ext.length <= 4 ? ext : "file";
  name.textContent = e.name;
  const where = searching ? e.path.slice(0, -e.name.length - 1) || "My files" : "";
  small.textContent = [e.dir ? "Folder" : size(e.size), e.dir ? "" : new Date(e.time * 1000).toLocaleDateString(), where.replace(/^\//, "")].filter(Boolean).join(" · ");
  box.className = "text";
  box.append(name, small);
  b.append(kind, box);
  let held = false, timer;
  b.addEventListener("pointerdown", () => { held = false; timer = setTimeout(() => { held = true; choose(e); }, 500); });
  for (const ev of ["pointerup", "pointercancel", "pointerleave"]) b.addEventListener(ev, () => clearTimeout(timer));
  b.addEventListener("contextmenu", ev => ev.preventDefault());
  b.addEventListener("click", () => {
    if (held) return;
    if (!e.dir) return choose(e);
    go(e.path);
  });
  li.append(b);
  return li;
}

function go(path) {
  folder = path;
  searching = $("search").value = "";
  listed = null;
  render(state);
  scrollTo(0, 0);
}

function choose(e) {
  if ($("sheet").open) return;
  chosen = e;
  text($("sheet-name"), e.name);
  text($("sheet-info"), e.dir ? "Folder" : size(e.size));
  $("do-open").hidden = $("do-share").hidden = e.dir;
  $("sheet").returnValue = "";
  $("sheet").showModal();
}

$("sheet").addEventListener("close", async () => {
  const e = chosen, what = $("sheet").returnValue;
  if (["open", "down", "share"].includes(what)) post("fetch", { path: e.path, kind: what });
  if (what === "rename") {
    const name = await askName("New name", e.name);
    if (name && name !== e.name) post("rename", { path: e.path, name });
  }
  if (what === "remove" && await ask(`Delete "${e.name}"${e.dir ? " and everything in it" : ""}? It is also deleted on your other devices. This cannot be undone.`, "Delete")) post("remove", { path: e.path });
});

function askName(label, value = "") {
  text($("name-label"), label);
  $("name-input").value = value;
  $("name-ask").returnValue = "";
  $("name-ask").showModal();
  $("name-input").setSelectionRange(0, value.lastIndexOf(".") > 0 ? value.lastIndexOf(".") : value.length);
  return new Promise(done => $("name-ask").addEventListener("close", () => done($("name-ask").returnValue === "ok" ? $("name-input").value.trim() : ""), { once: true }));
}

function renderJobs(jobs) {
  $("jobs-box").hidden = !jobs.length;
  const left = jobs.filter(j => j.state === "waiting" || j.state === "running").length, bad = jobs.filter(j => j.state === "failed").length;
  text($("jobs-title"), left ? `${left} in progress` : bad ? `${bad} failed` : "All done");
  $("jobs-clear").hidden = left === jobs.length;
  $("jobs").replaceChildren(...jobs.slice(0, 60).map(j => {
    const li = document.createElement("li"), line = document.createElement("div"), name = document.createElement("span"), small = document.createElement("small");
    li.className = j.state;
    line.className = "line";
    name.textContent = j.name;
    line.append(name);
    const verb = { up: "Uploading", down: "Saving", open: "Opening", share: "Preparing" }[j.kind];
    small.textContent = j.state === "failed" ? j.error : j.state === "waiting" ? "Waiting"
      : j.state === "done" ? { up: "Uploaded", down: "Saved in Download/Golder", open: "Opened", share: "Shared" }[j.kind]
        : j.size ? `${verb}, ${size(Math.min(j.done, j.size))} of ${size(j.size)}` : `${verb}, ${size(j.done)}`;
    if (j.state !== "done") {
      const b = document.createElement("button");
      b.className = "plain";
      b.textContent = j.state === "failed" ? "Retry" : "Cancel";
      b.addEventListener("click", () => post(j.state === "failed" ? "retry" : "cancel", { id: j.id }));
      line.append(b);
    }
    li.append(line, small);
    if (j.state === "running") {
      const bar = document.createElement("progress");
      bar.max = j.size || 1;
      if (j.size) bar.value = Math.min(j.done, j.size);
      li.append(bar);
    }
    return li;
  }));
}

$("up").addEventListener("click", () => golderBack());
$("upload").addEventListener("click", () => post("pick", { path: folder }));
$("new-folder").addEventListener("click", async () => {
  const name = await askName("Folder name");
  if (name) post("mkdir", { path: folder, name });
});
$("name-no").addEventListener("click", () => $("name-ask").close(""));
$("jobs-clear").addEventListener("click", () => post("clear_jobs"));
$("search").addEventListener("input", () => { searching = $("search").value.trim(); listed = null; render(state); });
$("menu-open").addEventListener("click", () => { $("menu").returnValue = ""; $("menu").showModal(); });
$("menu").addEventListener("close", () => {
  const what = $("menu").returnValue;
  if (what === "refresh") post("refresh");
  if (what === "limit") { $("limit").returnValue = ""; $("limit").showModal(); }
  if (what === "cleanup") $("cleanup").click();
  if (what === "logout") $("logout").click();
});

$("limit").addEventListener("close", () => { if ($("limit").returnValue) post("limit", { gb: Number($("limit").returnValue) }); });

// Android's back button. Returns false when there is nothing left to go back to.
window.golderBack = function () {
  const open = document.querySelector("dialog[open]");
  if (open) { open.returnValue = ""; open.close(); return true; }
  if (!state || state.stage !== "ready" || (folder === "/" && !searching)) return false;
  go(searching ? folder : folder.slice(0, folder.lastIndexOf("/")) || "/");
  return true;
};
