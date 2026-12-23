"use strict";
// Activity: uploads and downloads with progress, and the settings for them.
// Rows stay in the page and only their changed parts are written, otherwise a tap between two drawings gets lost.
const jobRows = new Map();              // id -> row
const jobStates = new Map();            // id -> state, to see what has just finished
const DID = { up: "Uploaded", down: "Saved in Download/Golder", open: "Opened", share: "Shared" };
const HOLD = {
  paused: ["pause", "Transfers are paused", "", "Continue", () => post("continue")],
  wifi: ["wifi", "Waiting for Wi-Fi", "They continue by themselves.", "Use mobile data", () => post("wifi_only", { on: false })],
  offline: ["offline", "No internet connection", "They continue by themselves."],
  overtime: ["clock", "Android paused the transfers", "It allows six hours a day in the background.", "Continue", () => post("continue")],
};

const jobLists = {};
for (const [state, title, label, run] of [
  ["now", "In progress"],
  ["waiting", "Waiting", "Cancel all", async () => {
    const n = state.jobCounts, all = n.waiting + n.running + n.paused;
    if (await ask(all === 1 ? "Cancel this transfer?" : `Cancel all ${all.toLocaleString("en")} transfers?`, "Cancel transfers", "Keep them")) post("cancel_all");
  }],
  ["failed", "Failed", "Retry all", () => post("retry")],
  ["done", "Finished", "Clear", () => post("clear_jobs", { state: "done" })],
]) {
  const box = make("div"), head = make("div", "jobs-head"), h = make("h2", "", title), list = make("ul", "jobs-list card");
  head.append(h);
  if (label) {
    const b = make("button", "plain", label);
    b.addEventListener("click", () => whileDisabled(b, async () => run()));
    head.append(b);
  }
  box.hidden = true;
  box.append(head, list);
  $("jobs-lists").append(box);
  jobLists[state] = { box, h, list, title };
}
$("jobs-none").append(...emptyState("activity", "Nothing is moving", "Uploads and files that you save to this phone show up here.", "Upload files", () => post("pick", { path: folder })).childNodes);

function jobRow(j) {
  const li = make("li", "item job"), words = make("span", "text"), bar = make("span", "job-bar");
  const button = (name, label, run) => {
    const b = make("button", "icon");
    b.append(icon(name));
    b.ariaLabel = label + " " + j.name;
    b.addEventListener("click", e => { e.stopPropagation(); quiet(run, { id: j.id }).then(refresh); });
    return b;
  };
  bar.append(make("i"));
  words.append(make("span", "", j.name), make("small"), bar);
  li.append(tile(j.kind === "share" && !j.name.includes(".") ? "file" : kindOf(j.name)), words);
  Object.assign(li, { note: words.children[1], fill: bar.firstChild, look: "",
    pause: button("pause", "Pause", "pause"), play: button("play", "Continue", "continue"), again: button("retry", "Try again:", "retry"), stop: button("close", "Cancel", "cancel") });
  li.addEventListener("click", () => { if (li.role === "button") showInFolder(li.where); });
  return li;
}

function drawJob(li, j, s) {
  const held = j.state === "running" && s.hold && (j.kind === "up" || j.kind === "down");
  const look = [j.state, held && "held", j.done && "begun", !j.size && "unsized"].filter(Boolean).join(" ");
  if (li.look !== look) {
    li.look = look;
    li.className = "item job " + look;
    const now = j.kind === "open" || j.kind === "share";
    const buttons = { running: now ? [li.stop] : [li.pause, li.stop], paused: [li.play, li.stop], waiting: [li.stop], failed: [li.again, li.stop], done: [] }[j.state];
    const old = [...li.querySelectorAll(".icon")];
    if (old.length !== buttons.length || old.some((b, i) => b !== buttons[i])) {
      old.forEach(b => b.remove());
      li.append(...buttons);
    }
    li.where = { path: j.path, id: j.fid };
    if (j.path && typeof showInFolder === "function") { li.role = "button"; li.tabIndex = 0; } else { li.removeAttribute("role"); li.removeAttribute("tabindex"); }
  }
  text(li.note, jobNote(j, s, held));
  if (j.size) {
    const part = `scaleX(${Math.min(1, j.done / j.size)})`;
    if (li.part !== part) li.fill.style.transform = li.part = part;
  }
}

function jobNote(j, s, held) {
  const all = j.size == null ? "" : size(j.size), so_far = j.size ? `${size(Math.min(j.done, j.size))} of ${all}` : size(j.done);
  if (j.state === "failed") return j.error || "Something went wrong";
  if (j.state === "done") return DID[j.kind] + (all && ", " + all);
  if (j.state === "paused") return "Paused" + (j.done ? ", " + so_far : all && ", " + all);
  if (j.state === "waiting") return j.again ? `${j.error}. Next try ${soon(j.again - Date.now() / 1000)}.` : all || "Waiting";
  if (held) return so_far;
  if (j.still) return so_far + ", waiting for Telegram";
  return [so_far, j.speed && size(j.speed) + "/s", j.speed && j.size && timeLeft((j.size - j.done) / j.speed)].filter(Boolean).join(", ");
}

function soon(seconds) {
  return seconds < 60 ? "in a moment" : `in ${Math.round(seconds / 60)} min`;
}

function timeLeft(seconds) {
  if (seconds < 60) return seconds < 10 ? "a few seconds left" : `${Math.ceil(seconds / 10) * 10} s left`;
  const min = Math.round(seconds / 60);
  if (min < 60) return min + " min left";
  return min < 48 * 60 ? `${Math.floor(min / 60)} h ${min % 60} min left` : `${Math.round(min / 1440)} days left`;
}

function renderJobs(jobs, s) {
  tellFinished(jobs);
  if (tabNow !== "activity") return;
  const n = s.jobCounts, left = n.waiting + n.running + n.paused, gone = new Set(jobRows.keys());
  const byList = { now: [], waiting: [], failed: [], done: [] };
  for (const j of jobs) byList[j.state === "running" || j.state === "paused" ? "now" : j.state].push(j);
  byList.now.reverse();                                             // the queue starts at the top, results with the newest
  byList.waiting.reverse();
  for (const [name, { box, h, list, title }] of Object.entries(jobLists)) {
    const total = name === "now" ? 0 : n[name], rows = byList[name].map(j => {
      let li = jobRows.get(j.id);
      if (!li) jobRows.set(j.id, li = jobRow(j));
      gone.delete(j.id);
      drawJob(li, j, s);
      return li;
    });
    box.hidden = !rows.length;
    text(h, total > 1 ? `${title}, ${total.toLocaleString("en")} files` : title);
    rows.forEach((li, i) => { if (list.children[i] !== li) list.insertBefore(li, list.children[i] || null); });
    while (list.children.length > rows.length) list.lastChild.remove();
  }
  for (const id of gone) jobRows.delete(id);

  $("jobs-none").hidden = jobs.length > 0;
  const paused = s.hold === "paused", pause = $("jobs-pause");
  pause.hidden = !left || paused;
  const speed = jobs.reduce((sum, j) => sum + (j.speed || 0), 0);
  $("jobs-sum").hidden = !left;
  text($("jobs-sum"), [`${left.toLocaleString("en")} ${left === 1 ? "file" : "files"} left`, s.jobBytes && size(s.jobBytes), speed && !s.hold && n.waiting && timeLeft(s.jobBytes / speed)].filter(Boolean).join(", "));
  drawHold(s, left);
}

function drawHold(s, left) {
  let what = left && HOLD[s.hold];
  if (!what && s.pausedUntil && s.jobs.some(j => j.kind === "up" && j.state === "waiting")) {
    const when = new Date(s.pausedUntil * 1000).toLocaleString([], { weekday: "long", hour: "numeric", minute: "2-digit" });
    what = ["limit", "Daily upload limit reached", `Uploads continue after ${when}, when Golder is open.`, "Change", () => showTab("settings")];
  }
  const box = $("jobs-hold");
  box.hidden = !what;
  if (!what || box.shows === what[1] + what[2]) return;
  box.shows = what[1] + what[2];
  const [title, note] = box.querySelector(".text").children, b = box.querySelector("button");
  box.querySelector("use").setAttribute("href", "phone/icons.svg#" + what[0]);
  text(title, what[1]);
  text(note, what[2]);
  note.hidden = !what[2];
  b.hidden = !what[3];
  text(b, what[3] || "");
  b.onclick = what[4] ? () => whileDisabled(b, what[4]) : null;
}

// A short message when something has finished while another screen is open.
let jobsSeen = false;
function tellFinished(jobs) {
  let saved = 0, failed = null;
  for (const j of jobs) {
    const before = jobStates.get(j.id);
    jobStates.set(j.id, j.state);
    if (before === j.state || !jobsSeen) continue;
    if (j.state === "done" && j.kind === "down") saved++;
    if (j.state === "failed" && j.error !== "Cancelled") failed = j;
  }
  jobsSeen = true;
  if (jobStates.size > 1000) for (const id of [...jobStates.keys()].slice(0, 500)) jobStates.delete(id);
  if (tabNow === "activity") return;
  if (failed) toast(`${failed.name}: ${failed.error}`, "Show", () => showTab("activity"));
  else if (saved && !jobs.some(j => j.kind === "down" && (j.state === "waiting" || j.state === "running"))) {
    toast(saved === 1 ? "Saved in Download/Golder" : `${saved} files saved in Download/Golder`);
  }
}

$("jobs-pause").addEventListener("click", () => whileDisabled($("jobs-pause"), () => post("pause")));
// Drawn as soon as the tab opens, not up to a second later.
new MutationObserver(() => { if (tabNow === "activity" && state?.stage === "ready") renderJobs(state.jobs, state); })
  .observe(document.body, { attributeFilter: ["data-tab"] });

// ---------------------------------------------------------------- settings
addSetting({ group: "Transfers", icon: "wifi", label: "Only on Wi-Fi", note: "Uploads and files that you save wait for a network without a data limit",
  get: s => s.wifiOnly, set: on => post("wifi_only", { on }) });
addSetting({ group: "Transfers", icon: "limit", label: "Daily upload limit", note: s => s.sentToday ? `${size(s.sentToday)} in the last 24 hours` : "A slower pace is easier on your Telegram account",
  options: [[10, "10 GB"], [20, "20 GB"], [50, "50 GB"], [0, "No limit"]], get: s => s.limit, set: gb => post("limit", { gb }) });
addSetting({ group: "Files", icon: "trash", label: "Temporary files", note: s => s.temp ? `${size(s.temp)} of opened and shared files on this phone` : "None on this phone",
  button: "Clear", off: s => !s.temp, run: async () => { const r = await post("clear_temp"); if (!r.error) toast("Temporary files deleted"); } });
addSetting({ group: "Security", icon: "lock", label: "App lock", note: "Asks for your fingerprint or screen lock when Golder opens. Uploads go on.",
  options: [[-1, "Off"], [0, "On, at once"], [60, "On, after 1 minute away"], [300, "On, after 5 minutes away"]], get: s => s.lock, set: after => post("lock", { after }) });
addSetting({ group: "Security", icon: "eye", label: "Hide in recent apps", note: s => s.lock >= 0 ? "Always on while the app lock is on" : "Android shows no picture of Golder in the list of recent apps",
  get: s => s.hide || s.lock >= 0, set: on => post("hide", { on }) });
