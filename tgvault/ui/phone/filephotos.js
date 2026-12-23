"use strict";
// The Photos screen: photos and videos of all folders by month, newest first.
let photos = [], photosOld = true, months = [];
const monthOf = new Intl.DateTimeFormat(undefined, { month: "long", year: "numeric" }), monthShort = new Intl.DateTimeFormat(undefined, { month: "short" });

const photoList = new LongList($("photo-list"), { make: photoCell, paint: paintRow, cells: { small: 64, medium: 92, large: 122 }, gap: 3 });
hands(photoList, (e, el) => openEntry(e, el, photos));

function photoCell(e) {
  const row = fileRow(e, true);
  row.querySelector(".name").remove();
  row.firstElementChild.ariaLabel = `${e.name}, ${e.kind === "video" ? "video, " : ""}${dateOf.format(new Date(e.time * 1000))}`;
  return row;
}

function photosChanged() {                          // a file was added, changed or deleted
  photosOld = true;
  if (tabNow === "photos") loadPhotos();
}
function photosShown() { if (photosOld) loadPhotos(); }     // called by shell.js when the tab is opened
function photosReset() { photos = months = []; photosOld = true; photoList.show([], true); }

async function loadPhotos() {
  photosOld = false;
  const asked = quiet("everywhere", { kinds: ["photo", "video"] });
  const r = await (photos.length ? asked : waitFor($("photo-list"), [$("no-photos")], asked));
  if (!r.items) { photosOld = true; return; }
  photos = r.items.sort((a, b) => b.time - a.time || collator.compare(b.name, a.name));
  months = [];
  let last = "";
  for (const e of photos) {
    const d = new Date(e.time * 1000), key = `${d.getFullYear()}-${d.getMonth()}`;
    if (key !== last) months.push({ key, day: d, title: monthOf.format(d), items: [] });
    last = key;
    months.at(-1).items.push(e);
  }
  for (const m of months) m.note = String(m.items.length);
  photoList.show(months, true);
  if (tabNow === "photos") keepPicked(photos);
  $("jump").hidden = months.length < 2;
  drawNothing($("no-photos"), !photos.length, () => ["photos", "No photos yet", "Photos and videos from all your folders are shown here by month. Tap the arrow below to upload some."]);
}

$("jump").addEventListener("click", () => {
  const years = new Map();
  for (const m of months) {
    const year = m.day.getFullYear();
    if (!years.has(year)) years.set(year, make("div"));
    const b = make("button", "", monthShort.format(m.day));
    b.ariaLabel = `${m.title}, ${many(m.items.length, "file")}`;
    b.addEventListener("click", () => { closeSheet($("months")); photoList.scrollTo("#" + m.key, 64); });
    years.get(year).prepend(b);                     // January first
  }
  $("months-list").replaceChildren(...[...years].flatMap(([year, box]) => [make("h2", "", String(year)), box]));
  openSheet($("months"));
});
