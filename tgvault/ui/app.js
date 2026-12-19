"use strict";
const $ = id => document.getElementById(id);
const STEP = { setup: 0, connecting: 1, login: 1, password: 1, opening: 2, passphrase: 2, ready: 3 };
const GONE = "Golder is not running. Start it again.";
let state = null, shown = null, tab = "qr";

async function post(action, body = {}) {
  let result;
  try {
    const r = await fetch("api/" + action, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    result = await r.json();
  } catch {
    result = { error: GONE };
  }
  await refresh();
  return result;
}

async function refresh() {
  try {
    state = await (await fetch("api/state")).json();
  } catch {
    text($("error"), GONE);
    return;
  }
  render(state);
}

function text(el, value) {
  if (el.textContent !== value) el.textContent = value;
  if (el.classList.contains("note")) el.hidden = !value;
}

function size(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < 4) { n /= 1024; i++; }
  return `${i && n < 100 ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}

function render(s) {
  text($("error"), s.error || s.drive?.error || "");
  text($("notice"), s.notice);
  text($("account"), s.account);
  $("steps").hidden = s.stage === "ready";
  for (const [i, li] of [...$("steps").children].entries()) {
    li.className = i < STEP[s.stage] ? "done" : i === STEP[s.stage] ? "now" : "";
    li.ariaCurrent = i === STEP[s.stage] ? "step" : null;
  }
  const changed = shown !== s.stage;
  shown = s.stage;
  for (const el of document.querySelectorAll("[data-stage]")) el.hidden = el.dataset.stage !== s.stage;
  if (changed) {
    document.querySelectorAll("main form").forEach(f => f.reset());     // secrets do not stay in the page
    if (s.stage === "setup" && s.apiId) $("api_id").value = s.apiId;
    if (s.stage === "login") tab = s.phone ? "phone" : "qr";
  }
  if (s.stage === "login") renderLogin(s);
  if (s.stage === "passphrase") renderPassphrase(s);
  if (s.stage === "ready") renderDrive(s);
  if (changed && s.stage !== "login") document.querySelector(`[data-stage=${s.stage}] input:not([type=checkbox])`)?.focus();
}

function renderLogin(s) {
  for (const t of ["qr", "phone"]) {
    $("tab-" + t).ariaSelected = String(t === tab);
    $("pane-" + t).hidden = t !== tab;
  }
  $("qr").hidden = !s.qr;
  $("qr").previousElementSibling.hidden = !!s.qr;
  if (s.qr && $("qr").src !== s.qr) $("qr").src = s.qr;
  const codeAppears = $("code-form").hidden && s.codeSent;
  $("code-form").hidden = !s.codeSent;
  if (codeAppears) $("code").focus();
  text($("send-code"), s.codeSent ? "Send a new code" : "Send code");
  $("send-code").classList.toggle("primary", !s.codeSent);
}

function renderPassphrase(s) {
  text($("pp-title"), s.newVault ? "Create a vault passphrase" : "Enter your vault passphrase");
  text($("pp-text"), s.newVault
    ? "Files are encrypted on this computer before they go to Telegram. You need this passphrase on every new computer. If you lose it, nobody can recover the files."
    : "This account already has a vault. Use the passphrase you chose when you created it.");
  $("pp-repeat").hidden = !s.newVault;
  text($("pp-button"), s.newVault ? "Create vault" : "Unlock");
}

function renderDrive(s) {
  const d = s.drive, letters = /^[A-Z]$/.test(d.place), count = s.files.toLocaleString("en") + (s.files === 1 ? " file" : " files");
  $("drive").classList.toggle("on", d.mounted);
  text($("drive-title"), d.mounting ? "Mounting the drive" : d.mounted ? (letters ? `Drive ${d.label} is ready` : "Drive is ready") : "Drive is not mounted");
  text($("drive-sub"), !s.online ? "Offline. Reconnecting to Telegram." : s.syncing ? "Reading the file list" : `${count}, ${size(s.bytes)}${letters ? "" : ", in " + d.label}`);
  const fixed = d.mounted || d.mounting;
  $("place").hidden = fixed || !letters;
  $("place-now").hidden = !fixed || !letters;
  $("place-icon").hidden = letters;                                       // a Mac has one fixed folder
  text($("place-now"), d.label);
  const places = JSON.stringify(d.places);
  if ($("place").dataset.places !== places) {
    $("place").dataset.places = places;
    $("place").replaceChildren(...Object.entries(d.places).map(([p, label]) => new Option(label, p, false, p === d.place)));
  }
  $("open").hidden = $("unmount").hidden = !d.mounted;
  $("mount").hidden = d.mounted || d.needsSetup || !!d.installing;
  $("mount").disabled = d.mounting;
  $("basic").hidden = d.mode !== "basic" && !d.installing;
  text($("basic-title"), d.needsSetup || d.installing ? "Set up your drive" : "Basic mode: files up to 50 MB only");
  const tools = "two free tools, WinFsp and rclone (about 35 MB). Windows asks for your permission once.";
  text($("basic-text"), d.installing || (d.needsSetup
    ? `Golder needs ${tools} Basic mode works without them, but only for files up to 50 MB.`
    : `Windows shows the size of your C: drive here, not Golder's. Full mode fixes this and handles files of any size. It needs ${tools}`));
  text($("full"), d.needsSetup ? "Set up drive" : "Turn on full mode");
  $("basic-buttons").hidden = !!d.installing;
  $("use-basic").hidden = !d.needsSetup;

  const sending = s.transfers.filter(t => t.state === "uploading").length, queued = s.waiting - sending;
  $("waiting").hidden = queued <= 0;
  text($("waiting"), d.mounted ? `${queued} more waiting to upload. Keep this computer on.`
    : `${queued} file(s) are not on Telegram yet. They continue when you mount the drive.`);
  $("no-transfers").hidden = s.transfers.length > 0 || queued > 0;
  $("transfers").replaceChildren(...s.transfers.map(row));
  $("refresh").disabled = s.syncing;
  if (document.activeElement !== $("autostart")) $("autostart").checked = s.autostart;
  const p = s.problems, more = p.length > 5 ? `\nand ${p.length - 5} more` : "";
  text($("problems"), p.length ? "Damaged on Telegram:\n" + p.slice(0, 5).join("\n") + more : "");
}

function row(t) {
  const li = document.createElement("li"), line = document.createElement("div");
  const name = document.createElement("span"), info = document.createElement("span");
  name.className = "name";
  name.textContent = name.title = t.path.slice(1);
  info.className = "info " + t.state;
  info.textContent = t.state === "failed" ? "Failed"
    : t.state === "uploading" && t.size ? `${size(t.done)} of ${size(t.size)}` : size(t.done);
  line.append(name, info);
  li.append(line);
  if (t.state === "failed") {
    const why = document.createElement("small");
    why.textContent = t.error;
    li.append(why);
  }
  if (t.state === "uploading") {
    const bar = document.createElement("progress");
    bar.ariaLabel = "Upload of " + t.path.slice(1);
    bar.max = t.size || 1;
    if (t.size) bar.value = t.done;
    li.append(bar);
  }
  return li;
}

function ask(question, yes, no = "Cancel") {
  text($("ask-text"), question);
  text($("ask-yes"), yes);
  $("ask-no").hidden = !no;
  $("ask").returnValue = "no";
  $("ask").showModal();
  return new Promise(done => $("ask").addEventListener("close", () => done($("ask").returnValue === "yes"), { once: true }));
}

async function whileDisabled(button, work) {
  button.disabled = true;
  try { await work(); } finally { button.disabled = false; }
}

for (const form of document.querySelectorAll("form[data-action]")) {
  form.addEventListener("submit", e => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    if (form.dataset.action === "passphrase") body.remember = "remember" in body;
    whileDisabled(e.submitter, () => post(form.dataset.action, body));
  });
}
for (const b of document.querySelectorAll("[data-do]")) {
  b.addEventListener("click", () => whileDisabled(b, () => post(b.dataset.do)));
}
$("tab-qr").addEventListener("click", () => { if (tab !== "qr") { tab = "qr"; post("qr"); } });
$("tab-phone").addEventListener("click", () => { tab = "phone"; render(state); $("phone").focus(); });
$("mount").addEventListener("click", () => post("mount", { place: $("place").value }));
$("help-open").addEventListener("click", () => $("help").showModal());
$("use-basic").addEventListener("click", e => whileDisabled(e.target, () => post("mount", { place: $("place").value })));
$("autostart").addEventListener("change", e => post("autostart", { on: e.target.checked }));
$("logout").addEventListener("click", async () => {
  if (await ask("Log out of Telegram on this computer? The drive closes. Your files stay in your account.", "Log out")) post("logout");
});
$("quit").addEventListener("click", async () => {
  const r = await post("quit_app");
  const later = r.resumes ? "They continue the next time Golder runs." : "They will not be complete.";
  if (r.waiting && await ask(`${r.waiting} file(s) are still uploading. ${later} Quit now?`, "Quit now")) {
    post("quit_app", { force: true });
  }
});
$("cleanup").addEventListener("click", async () => {
  const r = await post("cleanup");
  if (r.error) return;
  if (!r.count) return ask("Nothing to clean up.", "OK", "");
  const question = `Delete ${r.count} leftover message(s) from the vault channel? No file needs them. This cannot be undone.`;
  if (await ask(question, "Delete")) post("cleanup", { delete: true });
});

(async function poll() {
  await refresh();
  setTimeout(poll, document.hidden ? 4000 : 1000);
})();
