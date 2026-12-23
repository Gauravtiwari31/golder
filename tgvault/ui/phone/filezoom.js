"use strict";
// How large things are: the cells of the grid, also changed with two fingers, and how close the rows of the list are.
function setCells(value) {
  setPref("cells", value);
  for (const list of longLists) if (list.groups && list.grid) list.show(list.groups, true);
}

// The entry between the fingers stays there, everything else moves from its old place to the new one.
function zoom(list, step, y) {
  const names = Object.keys(list.cells), next = names[names.indexOf(cellSize()) + step];
  if (!next) return;
  const before = new Map([...list.live].filter(([key]) => !key.startsWith("#")).map(([key, { el }]) => [key, el.getBoundingClientRect()]));
  const far = r => Math.abs((r.top + r.bottom) / 2 - y);
  const held = [...before].sort((a, b) => far(a[1]) - far(b[1]))[0];
  setCells(next);
  if (held) list.hold({ key: held[0], off: held[1].top, i: 0, old: [] });
  list.draw();
  for (const [key, { el }] of list.live) {
    const a = before.get(key), b = el.getBoundingClientRect();
    if (a) glide(el, [{ transformOrigin: "0 0", transform: `translate(${a.left - b.left}px, ${a.top - b.top}px) scale(${a.width / b.width})` }, { transformOrigin: "0 0", transform: "none" }], 260);
    else glide(el, [{ opacity: 0 }, { opacity: 1 }], 260);
  }
}

for (const list of longLists) {
  let from = 0;
  const apart = t => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
  const move = ev => {
    if (ev.touches.length !== 2) return;
    ev.preventDefault();
    const now = apart(ev.touches), step = now > from * 1.25 ? 1 : now < from * .8 ? -1 : 0;
    if (!step) return;
    from = now;
    zoom(list, step, (ev.touches[0].clientY + ev.touches[1].clientY) / 2);
  };
  const end = () => list.box.removeEventListener("touchmove", move);
  list.box.addEventListener("touchstart", ev => {
    end();
    if (ev.touches.length !== 2 || !list.grid || !ev.cancelable) return;
    ev.preventDefault();                            // two fingers do not scroll
    from = apart(ev.touches);
    list.box.addEventListener("touchmove", move, { passive: false });       // only now: it would slow down scrolling
  }, { passive: false });
  for (const type of ["touchend", "touchcancel"]) list.box.addEventListener(type, end);
}

addSetting({ group: "Appearance", label: "Size of the grid", note: "Or use two fingers in the grid and in Photos",
  options: [["small", "Small"], ["medium", "Medium"], ["large", "Large"]], get: cellSize, set: setCells });
addSetting({ group: "Appearance", icon: "list", label: "List of files", options: [["comfortable", "Comfortable"], ["compact", "Compact"]],
  get: () => pref("rows", "comfortable"), set: value => { setPref("rows", value); drawFiles(); } });
