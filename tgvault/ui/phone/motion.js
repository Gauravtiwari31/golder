"use strict";
// Movement for the phone. Only transform and opacity move, a new movement takes over from the old one at once, and
// nothing here blocks the page. With "Remove animations" switched on in Android, things fade instead.
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const OUT = "cubic-bezier(.2, .8, .2, 1)", IN = "cubic-bezier(.4, 0, 1, .8)";

function glide(el, frames, duration, options = {}) {
  if (calm.matches) frames = frames.map(f => "opacity" in f ? { opacity: f.opacity } : {});
  return el.animate(frames, { duration: calm.matches ? 120 : duration, easing: OUT, ...options });
}

// What moves on a screen: the elements marked data-move, otherwise everything below the bar.
function movers() {
  const tab = document.querySelector(`.tab[id="${document.body.dataset.tab}"]`);
  if (!tab) return [];
  const marked = [...tab.querySelectorAll("[data-move]")].filter(el => !el.hidden);
  return marked.length ? marked : [...tab.children].filter(el => !el.hidden && !el.matches(".bar, .actions, dialog"));
}

// Changes the page with a movement: "in" (deeper), "out" (back), "fade". The old content starts to leave at the touch,
// also while change() still loads. Resolves when the new content is there, not when it has stopped moving.
let turn = 0;
async function moveTo(kind, change) {
  const mine = ++turn, way = { in: 1, out: -1 }[kind] || 0;
  const leaving = movers().map(el => glide(el, [{}, { opacity: 0, transform: `translateX(${-14 * way}px)` }], 90, { easing: IN, fill: "forwards" }));
  try {
    await change();
  } finally {
    leaving.forEach(a => a.cancel());
    if (mine === turn) movers().forEach(el => arrive(el, `translateX(${32 * way}px)`));
  }
}

function arrive(el, from = "translateY(10px)", duration = 240) {
  return glide(el, [{ opacity: 0, transform: from }, { opacity: 1, transform: "none" }], duration);
}

// Lets the first rows of a list appear one after the other. Only for a list that was not there before.
function appear(rows) {
  [...rows].slice(0, 12).forEach((el, i) => glide(el, [{ opacity: 0, transform: "translateY(12px)" }, { opacity: 1, transform: "none" }], 230, { delay: calm.matches ? 0 : i * 18, fill: "backwards" }));
}

// Opens something out of the element that was tapped. change() may return the element that opened; otherwise it is the
// open dialog or .viewer. A picture inside it marked data-hero flies from the tile, without one the whole viewer grows.
async function growFrom(el, change) {
  const from = el?.isConnected ? el.getBoundingClientRect() : null;
  const opened = viewerOf(await change());
  if (!opened) return;
  const hero = opened.querySelector("[data-hero]"), to = hero?.getBoundingClientRect();
  if (!from?.width || calm.matches) { glide(opened, [{ opacity: 0 }, { opacity: 1 }], 180); return; }
  if (to?.width) {
    glide(opened, [{ opacity: 0 }, { opacity: 1 }], 160);
    glide(hero, [{ transform: between(to, from) }, { transform: "none" }], 300);
  } else {
    glide(opened, [{ opacity: 0, transform: between(opened.getBoundingClientRect(), from) }, { opacity: 1, offset: .45 }, { opacity: 1, transform: "none" }], 280);
  }
}

// The way back: the viewer returns to the element, then change() closes it.
async function shrinkTo(el, change) {
  const opened = viewerOf(), r = el?.isConnected ? el.getBoundingClientRect() : null;
  const seen = r && r.width && r.bottom > 0 && r.top < innerHeight && !calm.matches;
  if (opened) {
    const hero = opened.querySelector("[data-hero]"), at = hero?.getBoundingClientRect(), moved = [];
    if (seen && at?.width) {
      const now = getComputedStyle(hero).transform;               // where a finger left it
      hero.style.transform = "none";
      const rest = hero.getBoundingClientRect();
      hero.style.transform = "";
      moved.push(glide(hero, [{ transform: now }, { transform: between(rest, r) }], 230, { fill: "forwards" }));
      moved.push(glide(opened, [{}, { opacity: 0 }], 230, { easing: IN, fill: "forwards" }));
    } else {
      moved.push(glide(opened, [{}, { opacity: 0, transform: seen ? between(opened.getBoundingClientRect(), r) : "translateY(24px)" }], 190, { easing: IN, fill: "forwards" }));
    }
    await Promise.allSettled(moved.map(a => a.finished));
    await change();
    moved.forEach(a => a.cancel());
  } else await change();
}

function viewerOf(el) {
  return el instanceof Element ? el : [...document.querySelectorAll(".viewer:not([hidden]), dialog[open]:not(.sheet)")].pop();
}

// The transform that puts a box where another one is. It covers it and keeps its own proportions.
function between(box, target) {
  const scale = Math.max(target.width / box.width, target.height / box.height);
  return `translate(${target.x + target.width / 2 - box.x - box.width / 2}px, ${target.y + target.height / 2 - box.y - box.height / 2}px) scale(${scale})`;
}

// ---------------------------------------------------------------- sheets
// Opening and closing is done by shell.css, so close() can be called at any time. Here is only the finger.
function openSheet(dialog) {
  dialog.style.transform = dialog.style.transition = "";
  dialog.returnValue = "";
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}

function closeSheet(dialog, value = "") { if (dialog.open) dialog.close(value); }

// A sheet that is scrolled down scrolls. At its top, a finger moving down takes the sheet along.
document.addEventListener("scroll", e => {
  if (e.target.matches?.(".sheet")) e.target.style.touchAction = e.target.scrollTop > 0 ? "pan-y" : "";
}, { capture: true, passive: true });

document.addEventListener("pointerdown", e => {
  const sheet = e.target.closest?.(".sheet[open]");
  if (!sheet || !e.isPrimary || sheet.scrollTop > 0 || e.target.closest("input, textarea, select, .scroll")) return;
  const start = e.clientY, startX = e.clientX, height = sheet.offsetHeight, base = new DOMMatrix(getComputedStyle(sheet).transform).m42;
  let dragging = false, y = 0, track = [[e.timeStamp, start]];
  const off = new AbortController(), on = (type, run) => sheet.addEventListener(type, run, { signal: off.signal });
  on("pointermove", m => {
    if (m.pointerId !== e.pointerId) return;
    const dy = m.clientY - start;
    if (!dragging) {
      if (Math.abs(dy) < 8 && Math.abs(m.clientX - startX) < 8) return;
      if (dy < 8 || Math.abs(m.clientX - startX) > dy) return off.abort();
      dragging = true;
      sheet.setPointerCapture(e.pointerId);
      sheet.style.transition = "none";
    }
    y = base + dy - 8;
    if (y < 0) y = y * 60 / (60 - y);                     // it resists when pulled up
    sheet.style.transform = `translateY(${y}px)`;
    sheet.style.setProperty("--held", Math.min(1, 1 - y / height));
    track = [...track.filter(t => m.timeStamp - t[0] < 90), [m.timeStamp, m.clientY]];
  });
  const end = u => {
    if (u.pointerId !== e.pointerId) return;
    off.abort();
    if (!dragging) return;
    sheet.addEventListener("click", c => { c.stopPropagation(); c.preventDefault(); }, { capture: true, once: true, signal: AbortSignal.timeout(50) });
    const [t0, y0] = track[0], [t1, y1] = track.at(-1), speed = u.timeStamp - t1 > 60 || t1 === t0 ? 0 : (y1 - y0) / (t1 - t0);
    const away = u.type === "pointerup" && y + speed * 120 > height * .4;
    // The sheet goes on at the speed of the finger: the curve starts 3.5 times steeper than its average.
    const rest = away ? height - y : Math.abs(y), ms = Math.max(120, Math.min(300, speed > 0 && away ? 3.5 * rest / speed : 260));
    sheet.style.transition = `transform ${ms}ms cubic-bezier(.2, .7, .4, 1), display ${ms}ms allow-discrete, overlay ${ms}ms allow-discrete`;
    sheet.style.transform = "";
    sheet.style.removeProperty("--held");
    if (away) closeSheet(sheet);
    setTimeout(() => { if (sheet.style.transition.includes(`transform ${ms}ms`)) sheet.style.transition = ""; }, ms + 60);
  };
  on("pointerup", end);
  on("pointercancel", end);
});

// A tap beside the sheet closes it.
document.addEventListener("click", e => {
  if (!e.target.matches?.(".sheet[open]")) return;
  const r = e.target.getBoundingClientRect();
  if (e.clientY < r.top || e.clientX < r.left || e.clientX > r.right) closeSheet(e.target);
});

// ---------------------------------------------------------------- messages
// A short message above the drive, with an optional button. A new one replaces the old one. It can be thrown aside.
let toastTimer;
function toast(message, label, action) {
  document.getElementById("toast")?.remove();
  clearTimeout(toastTimer);
  const box = document.createElement("div"), words = document.createElement("span");
  box.id = "toast";
  box.setAttribute("role", "status");
  words.textContent = message;
  box.append(words);
  const go = (x = 0) => {
    clearTimeout(toastTimer);
    glide(box, [{}, { opacity: 0, transform: x ? `translateX(${x}px)` : "translateY(16px)" }], 150, { easing: IN, fill: "forwards" }).finished.then(() => box.remove(), () => {});
  };
  if (label) {
    const b = document.createElement("button");
    b.textContent = label;
    b.addEventListener("click", () => { go(); action?.(); });
    box.append(b);
  }
  let from = null, dx = 0;
  box.addEventListener("pointerdown", e => { from = e.clientX; });
  box.addEventListener("pointermove", e => {
    if (from === null) return;
    dx = e.clientX - from;
    if (Math.abs(dx) > 8) { box.setPointerCapture(e.pointerId); box.style.transform = `translateX(${dx}px)`; box.style.opacity = 1 - Math.min(.7, Math.abs(dx) / 300); }
  });
  for (const type of ["pointerup", "pointercancel"]) box.addEventListener(type, () => {
    if (from === null) return;
    from = null;
    if (Math.abs(dx) > 70) return go(Math.sign(dx) * innerWidth);
    if (dx) glide(box, [{ transform: `translateX(${dx}px)` }, { transform: "none" }], 230);
    box.style.transform = box.style.opacity = "";
    dx = 0;
  });
  document.body.append(box);
  glide(box, [{ opacity: 0, transform: "translateY(24px)" }, { opacity: 1, transform: "none" }], 230);
  toastTimer = setTimeout(go, label ? 6000 : 3500);
}
