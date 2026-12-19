"""Manual check on a real Mac: the window, menu bar icon and drive together, with a pretend Telegram account.

    python tests/check_mac_app.py [folder for screenshots]
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path


def child(home: Path) -> None:
    """The real app, except that the Telegram account is fake."""
    from fake_app import Account, session_for
    from PyObjCTools import AppHelper

    from tgvault import system
    from tgvault.app import App
    from tgvault.shell import Shell
    system.prepare(home)
    shell = Shell(App(home, session_for(Account())), hidden=False)

    def poke():             # what a person would do with the mouse
        import AppKit
        while True:
            time.sleep(0.2)
            for name, action in (("close", lambda: AppHelper.callAfter(
                                     lambda: next(w for w in AppKit.NSApp.windows() if w.title() == "Golder").performClose_(None))),
                                 ("reopen", lambda: AppHelper.callAfter(
                                     lambda: AppKit.NSApp.delegate().applicationShouldHandleReopen_hasVisibleWindows_(AppKit.NSApp, False))),
                                 ("terminate", lambda: AppHelper.callAfter(AppKit.NSApp.terminate_, None))):
                if (home / name).exists():
                    (home / name).unlink()
                    action()
            visible = [w for w in AppKit.NSApp.windows() if w.isVisible() and w.title() == "Golder"]
            (home / "visible").write_text(str(len(visible)))
    threading.Thread(target=poke, daemon=True).start()
    shell.run()


def main() -> None:
    from tgvault.keeper import is_mounted
    from tgvault.mac import Mount
    shots = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    drive = Path(Mount.default_place())
    t0 = time.time()

    def say(*a):
        print(f"{time.time() - t0:5.1f}s", *a, flush=True)

    def wait(what, fn, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            try:
                if r := fn():
                    say("ok  ", what)
                    return r
            except (OSError, ValueError):
                pass
            time.sleep(0.2)
        raise AssertionError(what)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        home = Path(d).resolve()
        app = subprocess.Popen([sys.executable, __file__, "--child", str(home)])
        try:
            url = wait("app starts", lambda: (home / "app.url").read_text())

            def post(action, **body):
                r = urllib.request.Request(url + "api/" + action, json.dumps(body).encode(),
                                           {"Content-Type": "application/json"})
                return json.load(urllib.request.urlopen(r, timeout=30))

            def state():
                return json.load(urllib.request.urlopen(url + "api/state", timeout=30))

            def seen(n):
                return (home / "visible").read_text() == str(n)
            wait("window is visible", lambda: seen(1))
            time.sleep(3)
            subprocess.run(["screencapture", "-x", str(shots / "1-setup.png")])
            post("keys", api_id="1234567", api_hash="a" * 32)
            wait("login step", lambda: state()["stage"] == "login")
            post("phone", phone="+910000000000")
            post("code", code="12345")
            post("password", password="two-step")
            wait("passphrase step", lambda: state()["stage"] == "passphrase")
            post("passphrase", passphrase="correct horse battery", repeat="correct horse battery")
            wait("drive is mounted", lambda: state()["drive"]["mounted"] or state()["drive"]["error"])
            s = state()
            assert s["drive"]["mounted"], s["drive"]
            (drive / "hello.txt").write_text("from the Mac")
            wait("file arrives", lambda: state()["files"] == 1)
            time.sleep(2)
            subprocess.run(["screencapture", "-x", str(shots / "2-drive.png")])
            (home / "close").touch()
            wait("closing hides the window", lambda: seen(0))
            assert app.poll() is None and is_mounted(str(drive))
            (home / "reopen").touch()
            wait("the Dock icon brings it back", lambda: seen(1))
            (home / "terminate").touch()
            wait("Quit ends the app", lambda: app.poll() is not None)
            assert not is_mounted(str(drive)) and not drive.exists()
            say("ok   drive unmounted and its folder removed")
        finally:
            if app.poll() is None:
                app.kill()
            log = home / "app.log"
            if log.exists():
                print(log.read_text())
            log = home / "rclone.log"
            print("--- rclone.log\n" + (log.read_text()[-3000:] if log.exists() else "(none)"))
    print("PASS app")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        child(Path(sys.argv[2]))
    else:
        os.environ.setdefault("PYTHONPATH", os.pathsep.join(("tests", ".")))
        main()
