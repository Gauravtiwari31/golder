"use strict";
// How the app looks: light or dark, the colour combination (looks.css), and Golder's mark while something opens.

const LOOKS = [["blue", "Golder blue"], ["ocean", "Ocean"], ["forest", "Forest"], ["mint", "Mint"], ["sunset", "Sunset"], ["cherry", "Cherry"],
  ["rose", "Rose"], ["plum", "Plum"], ["gold", "Gold"], ["coffee", "Coffee"], ["graphite", "Graphite"], ["midnight", "Midnight"]];
const lookName = look => (LOOKS.find(l => l[0] === look) || LOOKS[0])[1];
const darkPhone = matchMedia("(prefers-color-scheme: dark)");
const chosenHere = {};                                              // an answer that was on its way must not bring the old choice back

function useLook(prefs = {}) {
  Object.assign(prefs, chosenHere);
  const root = document.documentElement, dark = prefs.theme === "dark" || (prefs.theme !== "light" && darkPhone.matches);
  root.dataset.theme = dark ? "dark" : "light";
  root.dataset.look = LOOKS.some(l => l[0] === prefs.look) ? prefs.look : "blue";
  root.toggleAttribute("data-black", !!prefs.black);
}
darkPhone.addEventListener("change", () => { if (state) useLook(state.prefs); });

// Changes theme, look, black or opening. The whole page fades into the new colours.
function chooseLook(name, value) {
  chosenHere[name] = value;
  quiet("pref", { name, value });
  const change = () => { useLook(state.prefs); tellLook(); };
  if (document.startViewTransition && !calm.matches && name !== "opening") document.startViewTransition(change).ready.catch(() => {});      // two quick taps
  else change();
}

// Android draws the start screen, the player and its bars in these colours, before and without this page.
function tellLook() {
  const root = document.documentElement, now = root.dataset.theme;
  const all = { look: root.dataset.look, black: root.hasAttribute("data-black"), opening: state?.prefs?.opening !== false };
  for (const theme of ["light", "dark"]) {
    root.dataset.theme = theme;
    const css = getComputedStyle(root), color = name => css.getPropertyValue(name).trim();
    all[theme] = { bg: color("--bg"), fill: color("--fill"), slab: color("--slab"), light: color("--light"), edge: color("--slab-line") };
  }
  root.dataset.theme = now;
  quiet("look", all);
}

// ---------------------------------------------------------------- the sheet with the looks
// Each look is shown as a tiny picture of the app in its own colours.
function openLooks() {
  if (!$("looks").children.length) $("looks").append(...LOOKS.map(([look, name]) => {
    const b = make("button", "look"), picture = make("span", "look-page"), head = make("span", "look-name", name);
    b.role = "radio";
    b.dataset.value = look;
    picture.dataset.look = look;
    picture.setAttribute("aria-hidden", "true");
    picture.append(make("i", "look-title"));
    for (let n = 0; n < 2; n++) {
      const row = make("i", "look-row");
      row.append(make("i"), make("i"));
      picture.append(row);
    }
    const bar = make("i", "look-bar"), add = make("i", "look-add");
    add.append(icon("arrow"));
    bar.append(make("i", "look-light"), add);
    picture.append(bar);
    b.append(picture, head);
    b.addEventListener("click", () => { markLook(look); chooseLook("look", look); });
    return b;
  }));
  markLook(document.documentElement.dataset.look);
  openSheet($("look-sheet"));
}

function markLook(look) {
  for (const b of $("looks").children) b.ariaChecked = String(b.dataset.value === look);
}

// ---------------------------------------------------------------- the mark
// The drive with the arrow above it. Its light runs while something loads. MainActivity draws the same mark in the same
// place before the page is there. ?light= is the time when its light started, so it goes on running where it was.
const lightStart = parseFloat(new URLSearchParams(location.search).get("light")) || 0;
function mark() {
  const el = $("opening").querySelector(".mark").cloneNode(true);
  runLight(el);
  return el;
}

function runLight(el) {
  requestAnimationFrame(() => { for (const a of el.querySelector(".mark-light").getAnimations()) a.currentTime = (Date.now() - lightStart) % 1600; });
}

// The loading sign for viewers and lists. show(0.42) for real progress, show(null) if nobody knows. It appears after 200 ms.
function loadingMark(words = "") {
  const box = make("div", "mark-wait"), sign = mark(), text1 = make("p", "", words), number = make("small");
  box.setAttribute("role", "status");
  box.append(sign, text1, number);
  box.say = words => text(text1, words);
  box.show = part => {
    const known = typeof part === "number" && part >= 0;
    sign.classList.toggle("known", known);
    if (known) sign.querySelector(".mark-level").style.transform = `translateX(${Math.min(1, part) * 100 - 100}%)`;
    text(number, known ? Math.floor(Math.min(1, part) * 100) + " %" : "");
  };
  return box;
}

const isOpening = stage => !stage || stage === "opening" || stage === "connecting";
let markIsUp = true;                                                // the page starts with it

// app.js asks for news once a second. While the app opens that would be up to a second of waiting for nothing.
async function hurry() {
  for (let n = 0; n < 80 && isOpening(document.body.dataset.stage); n++) {
    await new Promise(done => setTimeout(done, 120));
    if (!document.hidden) await refresh();
  }
}
addEventListener("DOMContentLoaded", hurry);

// Called at every change of the stage.
function openingStage(before, stage) {
  const box = $("opening"), sign = box.querySelector(".mark"), still = state?.prefs?.opening === false || calm.matches;
  sign.classList.toggle("still", still);
  if (isOpening(stage)) {
    if (!markIsUp) {                                                // the passphrase was right: the mark comes back
      markIsUp = true;
      hurry();
      box.classList.remove("gone");
      runLight(sign);
      if (still) glide(sign, [{ opacity: 0 }, { opacity: 1 }], 160);
      else arriveMark(sign);
    }
    return false;
  }
  if (!markIsUp) return false;
  markIsUp = false;
  const nav = $("nav"), ready = stage === "ready", sideways = getComputedStyle(nav).flexDirection === "column";
  const gone = move => move.finished.catch(() => {}).then(() => {
    if (!markIsUp) box.classList.add("gone");
    for (const part of [sign, ...sign.children]) part.getAnimations().forEach(a => a.cancel());      // it starts from its place again
  });
  if (still || !ready || sideways) {
    gone(glide(sign, [{ opacity: 1 }, { opacity: 0, transform: still ? "none" : "translateY(-60px)" }], still ? 120 : 200, { easing: IN, fill: "forwards" }));
    return false;
  }
  landMark(sign, nav, gone);
  return true;
}

// As in Opening.java: the drive slides in, the arrow rises from behind it.
function arriveMark(sign) {
  glide(sign.querySelector(".mark-drive"), [{ opacity: 0, transform: "translateY(28px)" }, { opacity: 1, offset: .4 }, { opacity: 1, transform: "none" }], 260);
  glide(sign.querySelector(".mark-arrow"), [{ opacity: 0, transform: "translateY(64px)" }, { opacity: 1, offset: .3 }, { opacity: 1, transform: "none" }], 360, { delay: 120, fill: "backwards", easing: "cubic-bezier(.3, 1.35, .5, 1)" });
}

// The app is ready: the drive becomes the bar at the bottom, the arrow becomes the upload button.
function landMark(sign, nav, gone) {
  const drive = sign.querySelector(".mark-drive"), arrow = sign.querySelector(".mark-arrow"), time = 420;
  const d = drive.getBoundingClientRect(), n = nav.getBoundingClientRect(), a = arrow.getBoundingClientRect(), b = $("add").getBoundingClientRect();
  const middle = r => [r.x + r.width / 2, r.y + r.height / 2], [dx, dy] = middle(d), [nx, ny] = middle(n), [ax, ay] = middle(a), [bx, by] = middle(b);
  glide(nav, [{ transform: `translate(${dx - nx}px, ${dy - ny}px) scale(${d.width / n.width}, ${d.height / n.height})` }, { transform: "none" }], time);
  for (const part of nav.children) if (!part.hidden) glide(part, [{ opacity: 0 }, { opacity: 0, offset: .3 }, { opacity: 1 }], time, { easing: "ease-out" });
  glide(drive, [{ opacity: 0 }, { opacity: 0 }], time, { fill: "forwards" });
  gone(glide(arrow, [{ opacity: 1, transform: "none" }, { opacity: 1, offset: .35 }, { opacity: 0, transform: `translate(${bx - ax}px, ${by - ay}px) scale(${30 / a.width})` }], time, { fill: "forwards" }));
}

runLight($("opening"));
{
  const white = mark();                                             // the first screens have it on the filled bar
  white.classList.add("white");
  document.querySelector(".top img").replaceWith(white);
}
