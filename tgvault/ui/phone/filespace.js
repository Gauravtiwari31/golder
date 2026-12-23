"use strict";
// The storage overview: what needs the room, the largest files and files that are stored more than once.
PLACES.space = { title: () => "Storage", ask: () => ["space", {}], draw: drawSpace };
PLACES.same = { title: () => "Duplicates", ask: () => ["space", {}], draw: drawSame,
  nothing: () => ["copy", "Nothing is stored twice", "Files with the same content would be listed here."] };

function drawSpace(p, r) {
  const kinds = Object.entries(r.kinds).filter(([, [n]]) => n).sort((a, b) => b[1][1] - a[1][1]);
  const files = kinds.reduce((n, [, k]) => n + k[0], 0), bytes = kinds.reduce((n, [, k]) => n + k[1], 0);
  const total = make("p", "total"), parts = make("div", "parts"), card = make("div", "card"), more = make("div", "card");
  total.append(make("b", "", size(bytes)), `in ${many(files, "file")}`);
  parts.append(...kinds.filter(([, k]) => k[1]).map(([kind, k]) => {
    const part = make("i");
    part.dataset.of = kind;
    part.style.flexGrow = k[1] / bytes;
    return part;
  }));
  card.append(...kinds.map(([kind, k]) => {
    const dot = make("span", "dot"), b = spaceRow(dot, KIND_NAMES[kind], many(k[0], "file"), size(k[1]), () => go({ kind: "all", filter: kind, order: "-size" }));
    dot.dataset.of = kind;
    return b;
  }));
  more.append(
    spaceRow(icon("copy"), "Duplicates", r.groups ? `${many(r.groups, "file")} with copies` : "No file is stored twice", r.extra ? size(r.extra) : "", () => go({ kind: "same", filter: "all" })),
    spaceRow(icon("sort"), "All files by size", "", "", () => go({ kind: "all", filter: "all", order: "-size" })));
  $("space").replaceChildren(...(files ? [total, parts, card, make("h2", "", "Free some room"), more] : []));
  listing = r.largest;
  fileList.show([{ title: files ? "Largest files" : "", items: listing }], false);
  drawNothing($("nothing"), !files, () => ["drive", "Nothing stored yet", "When you have uploaded files, you see here which of them need the most room."]);
}

function spaceRow(first, label, note, value, run) {
  const b = make("button", "item"), words = make("span", "text");
  words.append(make("span", "", label));
  if (note) words.append(make("small", "", note));
  b.append(first, words, make("span", "value", value), icon("chevron"));
  b.addEventListener("click", run);
  return b;
}

function drawSame(p, r) {
  const hint = make("p", "hint", "These files have exactly the same content. Hold a file to select it, then select the copies you do not need and tap Delete.");
  $("space").hidden = !r.same.length;
  $("space").replaceChildren(hint);
  listing = r.same.flat();
  fileList.show(r.same.map(g => ({ key: g[0].id, title: many(g.length, "copy").replace("copys", "copies"), note: `${size(g[0].size)} each`, items: g })), pref("grid", false));
  drawNothing($("nothing"), !listing.length, () => PLACES.same.nothing());
}

// How many files would be gone completely if these were deleted. Only known in the list of copies.
function everyCopy(entries) {
  if (place.kind !== "same") return 0;
  const ids = new Set(entries.map(e => e.id));
  return found.same.filter(g => g.every(e => ids.has(e.id))).length;
}
