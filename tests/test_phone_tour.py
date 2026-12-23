"""The film about Golder: the same moment is always the same picture, every step opens, and nothing is sent while it runs.
It needs a browser, so that part runs only where Microsoft Edge or Chrome is installed."""
import asyncio
import json
import mimetypes
import re
from pathlib import Path

import pytest
from aiohttp import web
from browser import BROWSER, in_page

from tgvault.app import SECURE, UI
from tgvault.phone import PAGE as HEADERS, PhoneApp

PHONE = UI / "phone"
FILM = (PHONE / "tour_film.js").read_text(encoding="utf-8")


def test_the_film_is_loaded_only_when_it_is_needed():
    assert "tour" in PhoneApp.ui_files("js")
    assert "tour_film" not in PhoneApp.ui_files("js") and "tour_film" not in PhoneApp.ui_files("css")


def test_time_decides_everything():
    assert not re.search(r"Math\.random|setInterval|Date\.now", FILM)


def test_all_steps_and_their_facts():
    titles = re.findall(r"length: \d+, [^\"]*title: \"([^\"]+)\", text: \"", FILM)
    assert titles == ["Your Telegram becomes your drive", "Get your API ID and API Hash", "Paste them into Golder", "Log in to Telegram",
                      "Choose a passphrase", "Upload", "Open it here", "The same files on your computer"]
    for fact in ("unofficial app, not made by Telegram", "inside the Telegram app, not by SMS", "without the word Telegram", "at least 12 letters",
                 "Nobody can reset it", "Never give the code to anybody"):
        assert fact in FILM
    assert 55_000 <= sum(map(int, re.findall(r"length: (\d+), [^\"]*title: ", FILM))) <= 76_000
    assert not re.search(r"unlimited|free cloud|\bofficial\b", FILM, re.I)



def opus_seconds(file: Path) -> float:
    """An Opus file counts its samples at 48 kHz; the last page of the file has the number at its end."""
    data = file.read_bytes()
    assert data[:4] == b"OggS" and b"OpusHead" in data[:100]
    last, skip = data.rindex(b"OggS"), data.index(b"OpusHead") + 10
    return (int.from_bytes(data[last + 6:last + 14], "little") - int.from_bytes(data[skip:skip + 2], "little")) / 48000


def test_the_sound_fits_the_film():
    long = sum(map(int, re.findall(r"length: (\d+), [^\"]*title: ", FILM))) / 1000
    for name in ("tour_voice.opus", "tour_music.opus"):
        assert re.fullmatch(PhoneApp.UI_FILES, "phone/" + name)
        assert mimetypes.MimeTypes(filenames=()).guess_type(name)[0] == "audio/opus"        # what Android's Python knows
        assert abs(opus_seconds(PHONE / name) - long) < .2, name
        assert (PHONE / name).stat().st_size < 700_000


PAGE = """<!doctype html><html lang="en" data-theme="light"><meta charset="utf-8"><title>Film</title>
<link rel="stylesheet" href="app.css"><link rel="stylesheet" href="phone/theme.css"><link rel="stylesheet" href="phone/looks.css"><link rel="stylesheet" href="phone/shell.css">
<body data-stage="setup"><div class="top"></div><div id="demo-offer"><button id="demo-start"></button></div><main></main><script src="stage.js"></script></body></html>"""

# What the film needs from the other scripts of the page.
STAGE = """
const sounds = [], RealAudio = Audio;
window.Audio = function (src) { const a = new RealAudio(src); sounds.push(a); return a; };
const $ = id => document.getElementById(id), calm = { matches: false }, asked = [];
const text = (el, t) => { if (el.textContent !== t) el.textContent = t; };
const make = (tag, look, words) => { const el = document.createElement(tag); if (look) el.className = look; if (words !== undefined) el.textContent = words; return el; };
const icon = () => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("class", "i"); return s; };
const tile = kind => { const t = make("span", "tile"); t.dataset.kind = kind; return t; };
const mark = () => { const m = make("span", "mark"); m.append(make("i", "mark-arrow"), make("i", "mark-drive"), make("i", "mark-light")); return m; };
const addSetting = () => {}, tellBack = () => {}, screens = [], quiet = (name, { black }) => screens.push(name + black), post = (...a) => asked.push(a);
const loadScript = name => new Promise((done, not) => { const s = make("script"); s.src = `phone/${name}.js`; s.onload = done; s.onerror = not; document.head.append(s); });
for (const stage of ["setup", "login", "passphrase"]) { const s = make("section"); s.dataset.stage = stage; s.append(make("h1", "", stage)); const d = make("details"); d.append(make("summary")); s.append(d); document.querySelector("main").append(s); }
{ const s = make("script"); s.src = "phone/tour.js"; document.head.append(s); }
"""

CHECK = """(async () => {
  for (let n = 0; n < 100 && !window.golderTour; n++) await new Promise(r => setTimeout(r, 50));
  const out = { early: !!golderTour.film, wrong: [], steps: [] };
  await golderTour.open();
  const seen = () => [...document.querySelectorAll("#tour .on, #tour .on *, .tour-words > div")].map(e => { const c = getComputedStyle(e); return c.opacity === "0" ? "" : c.opacity + c.transform; }).join("|");
  out.length = golderTour.length;
  for (let ms = 0; ms <= golderTour.length; ms += 1511) {
    golderTour.show(ms); const one = seen();
    golderTour.show((ms * 7 + 12345) % golderTour.length); golderTour.show(ms);
    if (one !== seen()) out.wrong.push(ms);
  }
  for (let n = 0; n < golderTour.film.steps; n++) {
    await golderTour.open(n);
    out.steps.push(document.querySelector(".tour-bars [aria-current]").ariaLabel);
    if (!document.querySelector(".tour-picture").ariaLabel) out.wrong.push("no words for the picture of step " + n);
  }
  const wait = ms => new Promise(r => setTimeout(r, ms)), playing = () => sounds.map(a => !a.paused).join();
  await golderTour.open(3);
  for (let n = 0; n < 60 && !(sounds[0].currentTime > 29.5 && playing() === "true,true"); n++) await wait(50);
  const from = performance.now(), voice = sounds[0].currentTime;
  await wait(1200);
  out.drift = sounds[0].currentTime - voice - (performance.now() - from) / 1000;
  out.voice = voice;
  out.sound = [playing()];
  const loud = document.querySelector(".tour-keys button:last-child");
  loud.click(); out.sound.push(playing(), loud.ariaLabel);
  loud.click(); await wait(300); out.sound.push(playing(), loud.ariaLabel);
  golderTour.close();
  await wait(100);                       // "close" is told a moment later
  out.sound.push(playing());
  out.open = $("tour").open;
  out.asked = asked.length;
  out.screens = [...new Set(screens)];
  return JSON.stringify(out);
})()"""


async def in_browser():
    async def page(_):
        return web.Response(text=PAGE, content_type="text/html", headers=HEADERS)

    async def stage(_):
        return web.Response(text=STAGE, content_type="text/javascript", headers=SECURE)

    app = web.Application()
    app.add_routes([web.get("/", page), web.get("/stage.js", stage), web.static("/", UI)])
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    try:
        return json.loads(await in_page(f"http://127.0.0.1:{runner.addresses[0][1]}/", CHECK))
    finally:
        await runner.cleanup()


@pytest.mark.skipif(not BROWSER, reason="needs Microsoft Edge or Chrome")
def test_the_same_moment_is_the_same_picture():
    r = asyncio.run(in_browser())
    assert not r["early"], "the film was loaded before anybody asked for it"
    assert not r["wrong"]
    assert len(r["steps"]) == 8 and all(s.startswith(f"Part {n + 1} of 8: ") for n, s in enumerate(r["steps"]))
    assert not r["open"] and not r["asked"]
    assert r["screens"] == ["screentrue", "screenfalse"]          # white signs above it, and back again
    assert r["length"] == sum(map(int, re.findall(r"length: (\d+), [^\"]*title: ", FILM)))
    assert 29.3 < r["voice"] < 33 and abs(r["drift"]) < .4       # the voice is where the film is, and goes on with it
    assert r["sound"] == ["true,true", "false,false", "Turn the sound on", "true,true", "Turn the sound off", "false,false"]
