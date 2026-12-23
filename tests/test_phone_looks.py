"""The colour combinations of the phone app: everything can be read in every look, light, dark and pure black."""
import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

PHONE = Path(__file__).resolve().parents[1] / "tgvault" / "ui" / "phone"
LOOKS = re.findall(r'\["([a-z]+)", "[^"]+"\]', re.search(r"const LOOKS = (.+?);", (PHONE / "look.js").read_text(encoding="utf-8"), re.S)[1])


def blocks(file: str) -> dict[str, dict[str, str]]:
    """selector -> its colours"""
    css = re.sub(r"/\*.*?\*/", "", (PHONE / file).read_text(encoding="utf-8"), flags=re.S)
    return {pick.strip(): found for pick, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
            if (found := dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-f]{3,6})\b", body)))}


THEME, LOOK = blocks("theme.css"), blocks("looks.css")
BASE = {"light": THEME[":root"], "dark": THEME[":root[data-theme=dark]"]}


def own(look: str, mode: str) -> dict[str, str]:
    return LOOK[f"[data-look={look}]" if mode == "light" else f"[data-theme=dark][data-look={look}], [data-theme=dark] [data-look={look}]"]


def light(color: str) -> float:
    color = color[1:] if len(color) == 7 else "".join(c * 2 for c in color[1:])
    r, g, b = (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in (int(color[i:i + 2], 16) / 255 for i in (0, 2, 4)))
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a: str, b: str) -> float:
    a, b = sorted((light(a), light(b)), reverse=True)
    return (a + .05) / (b + .05)


def test_there_are_twelve_looks_and_all_set_the_same_colours():
    assert len(LOOKS) == len(set(LOOKS)) == 12
    names = {frozenset(own(look, mode)) for look in LOOKS for mode in BASE}
    assert len(names) == 1
    assert not names.pop() & {"--bad", "--bad-bg", "--bad-fill", "--ok", "--warn", "--t-pdf"}      # these have a meaning
    assert len(LOOK) == 2 * 12 + 1                                                                 # and pure black


def test_the_first_look_is_the_one_of_theme_css():
    same = lambda c: c if len(c) == 7 else "#" + "".join(x * 2 for x in c[1:])
    for mode, colors in BASE.items():
        assert own("blue", mode) == {k: same(colors[k]) for k in own("blue", mode)}
    assert THEME[":root:not([data-theme=light])"] == BASE["dark"]


@pytest.mark.parametrize("mode", ["light", "dark", "black"])
@pytest.mark.parametrize("look", LOOKS)
def test_everything_can_be_read(look, mode):
    kind = "light" if mode == "light" else "dark"
    c = {"--white": "#ffffff"} | BASE[kind] | own(look, kind) | ({"--bg": "#000000"} if mode == "black" else {})
    pages = "--bg", "--card", "--raised", "--press"
    text = [(a, b) for a in ("--ink", "--soft", "--blue") for b in (*pages, "--tint")] + [("--bad", b) for b in ("--bg", "--card", "--raised", "--bad-bg")]
    text += [("--ink", "--chosen"), ("--white", "--fill"), ("--white", "--fill-press"), ("--white", "--bad-fill"), ("--white", "--slab"), ("--white", "--slab-press"),
             ("--slab-soft", "--slab"), ("--slab-soft", "--slab-press"), ("--ok", "--card"), ("--warn", "--card")]
    text += [(k, k + "-bg") for k in c if k + "-bg" in c and k.startswith("--t-") and k != "--t-folder"]
    signs = [("--fill", "--bg"), ("--light", "--slab"), ("--t-folder", "--t-folder-bg")]
    low = [f"{a} on {b}: {contrast(c[a], c[b]):.2f}" for pairs, least in ((text, 4.5), (signs, 3)) for a, b in pairs if contrast(c[a], c[b]) < least]
    assert not low, low


def test_looks_are_different_from_each_other():
    """Two looks that nobody can tell apart would be one too many."""
    parts = lambda c: [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    for n, a in enumerate(LOOKS):
        for b in LOOKS[n + 1:]:
            far = sum(sum(abs(x - y) for x, y in zip(parts(own(a, "light")[k]), parts(own(b, "light")[k]))) for k in ("--bg", "--slab", "--fill", "--light"))
            assert far > 90, (a, b, far)


def test_the_start_screen_of_android_has_the_same_colours():
    def styles(folder: str) -> dict[str, dict[str, str]]:
        xml = (PHONE.parents[2] / "android/app/src/main/res" / folder / "looks.xml").read_text(encoding="utf-8")
        ElementTree.fromstring(xml.encode())
        return {name: dict(re.findall(r'<item name="(mark\w+)">(#[0-9a-f]{6})</item>', body)) for name, body in re.findall(r'<style name="Look\.([\w.]+)"[^>/]*>(.*?)</style>', xml)}

    def five(look: str, mode: str) -> dict[str, str]:
        c = own(look, "light" if mode == "light" else "dark") | ({"--bg": "#000000"} if mode == "black" else {})
        return {"markBg": c["--bg"], "markSlab": c["--slab"], "markFill": c["--fill"], "markLight": c["--light"], "markEdge": c["--slab-line"]}

    day, night = styles("values"), styles("values-night")
    for look in LOOKS:
        assert day[look] == five(look, "light") and night[look] == five(look, "dark") and night[look + ".auto"] == five(look, "black")
        assert all(day[f"{look}.{mode}"] == five(look, mode) for mode in ("light", "dark", "black"))
        assert all(day[f"{look}{mode}.still"] == {} for mode in ("", ".light", ".dark", ".black", ".auto"))
    assert len(day) == 9 * len(LOOKS) and len(night) == 2 * len(LOOKS)
