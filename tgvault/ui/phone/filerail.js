"use strict";
// The handle at the right edge of a long list: it appears while scrolling, and dragging it goes anywhere quickly.
{
  const rail = $("rail"), word = $("rail-word");
  let drag = null, hiding = 0, place = null;          // place: [top, length] of its way, measured when it appears
  const listNow = () => ({ files: fileList, photos: photoList })[tabNow];
  const range = () => document.scrollingElement.scrollHeight - innerHeight;
  const track = () => { const top = document.querySelector(".tab#" + tabNow + " .bar").offsetHeight + 8; return [top, innerHeight - rail.offsetHeight - 120 - top]; };

  // Where the list is now, in the order that is chosen.
  function label(list) {
    const at = list.tiles[list.first(document.querySelector("#" + tabNow + " .bar").offsetHeight - list.box.getBoundingClientRect().top)], e = at?.e || list.tiles[list.tiles.indexOf(at) + 1]?.e;
    if (!e) return "";
    const by = list === photoList ? "time" : order().replace("-", "");
    return e.dir ? "Folders" : by === "time" ? monthOf.format(new Date(e.time * 1000)) : by === "size" ? size(e.size) : by === "kind" ? ending(e).toUpperCase() || "No type" : e.name;
  }

  function draw() {
    const list = listNow();
    if (!list || picked && !drag || list.height < 4 * innerHeight || range() <= 0) { rail.hidden = true; return; }
    if (rail.hidden || !place) { rail.hidden = false; place = track(); }
    const [top, length] = place;
    rail.style.transform = `translateY(${top + Math.min(1, scrollY / range()) * length}px)`;
    if (drag) text(word, label(list));
    clearTimeout(hiding);
    if (!drag) hiding = setTimeout(() => { rail.hidden = true; }, 1400);
  }
  addEventListener("scroll", draw, { passive: true });

  rail.addEventListener("pointerdown", ev => {
    drag = { y: ev.clientY, from: Math.min(1, scrollY / range()) };
    rail.setPointerCapture(ev.pointerId);
    rail.classList.add("held");
    draw();
  });
  rail.addEventListener("pointermove", ev => {
    if (!drag) return;
    const part = drag.from + (ev.clientY - drag.y) / place[1];
    scrollTo(0, Math.max(0, Math.min(1, part)) * range());
  });
  for (const type of ["pointerup", "pointercancel"]) rail.addEventListener(type, () => { drag = null; rail.classList.remove("held"); draw(); });
}

// When the font size of the phone changes, every row gets another height.
const probe = make("span", "probe", "A");
probe.ariaHidden = "true";
document.body.append(probe);
new ResizeObserver(() => { for (const list of longLists) if (list.groups) list.show(list.groups, list.grid); }).observe(probe);
