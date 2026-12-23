"use strict";
// The film that shows how to set up and use Golder: a card on the first page, "Show me" on the pages after it, and a row
// in the settings. The film itself is in tour_film.js and tour_film.css, its sound in tour_voice.opus and tour_music.opus,
// all loaded when somebody needs it.

let tourLoaded;
function loadTour() {
  return tourLoaded ||= new Promise((done, not) => {
    const css = make("link");
    css.rel = "stylesheet";
    css.href = "phone/tour_film.css";
    css.onload = () => loadScript("tour_film").then(done, not);
    css.onerror = not;
    document.head.append(css);
  }).catch(e => { tourLoaded = null; throw e; });
}

// length and show(ms) are for filming it: show() draws exactly that moment and stands still.
window.golderTour = {
  get length() { return this.film ? this.film.length : 0; },
  async open(step = 0) { await loadTour(); this.film.open(step); },
  show(ms) { this.film.show(ms); },
  close() { this.film?.close(); },
};

{
  const card = make("button", "slab"), play = make("span", "tour-play"), words = make("span", "tour-card-words"), peek = make("span", "tour-peek");
  card.id = "tour-card";
  card.dataset.stage = "setup";
  card.hidden = true;
  card.setAttribute("aria-label", "How Golder works, a film of 1 minute with sound");
  play.append(icon("play"));
  words.append(play, make("b", "", "How Golder works"), make("small", "", "1 minute, with sound"));
  peek.setAttribute("aria-hidden", "true");
  card.append(words, peek);
  card.addEventListener("click", () => golderTour.open());
  document.querySelector(".top").after(card);

  // "Show me" opens the film at the step for this page.
  for (const [stage, step] of [["setup", 1], ["login", 3], ["passphrase", 4]]) {
    const page = document.querySelector(`main > [data-stage=${stage}]`), b = make("button", "tour-show", "Show me");
    b.type = "button";
    b.prepend(icon("play"));
    b.addEventListener("click", () => golderTour.open(step));
    if (stage === "setup") page.querySelector("summary").after(b);
    else {
      const line = make("div", "tour-title"), title = page.querySelector("h1");
      title.before(line);
      line.append(title, b);
    }
  }
  addSetting({ group: "About", icon: "play", label: "How to use Golder", note: "A film of 1 minute", run: () => golderTour.open() });
}

// Called by shell.js at every change of the stage. Only the first page loads the film by itself, for its card.
function tourStage(stage) {
  if (stage !== "setup") return golderTour.film?.peek(null);
  loadTour().then(() => { if (document.body.dataset.stage === "setup") golderTour.film.peek(document.querySelector(".tour-peek")); }, () => {});
}
