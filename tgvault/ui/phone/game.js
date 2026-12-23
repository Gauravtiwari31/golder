"use strict";
// Hidden on purpose, so the help says nothing about it. Not in the build for Google Play, see build.gradle.
{
  const card = document.querySelector("#settings .account"), dot = $("set-online").firstElementChild;
  let taps = 0, last = 0;

  const middle = () => { const r = dot.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; };

  // The dot becomes the sun of the game, and the game goes on from there.
  async function rise() {
    const [x, y] = middle(), sun = make("i");
    const far = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    Object.assign(sun.style, { position: "fixed", zIndex: 99, left: x - far + "px", top: y - far + "px", width: 2 * far + "px", height: 2 * far + "px", borderRadius: "50%", background: "#f2a81d" });
    document.body.append(sun);
    await sun.animate([{ transform: `scale(${4 / far})` }, { transform: "scale(1)" }], { duration: calm.matches ? 1 : 460, easing: "cubic-bezier(.5, 0, .3, 1)" }).finished;
    await post("game");
    setTimeout(() => sun.remove(), 1500);
  }

  card.addEventListener("pointerup", e => {
    const [x, y] = middle();
    const near = Math.hypot(e.clientX - x, e.clientY - y) < 24;
    taps = !near ? 0 : e.timeStamp - last < 700 ? taps + 1 : 1;
    last = e.timeStamp;
    if (taps > 3) dot.animate({ transform: ["none", `scale(${taps / 2})`, "none"] }, { duration: 260, easing: OUT });
    if (taps === 7) {
      taps = 0;
      rise();
    }
  });
}
