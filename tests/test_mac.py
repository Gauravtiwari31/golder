"""The macOS half. The keeper tests run on any Unix, the Keychain and login item only on a real Mac."""
import os
import plistlib
import signal
import subprocess
import sys
import time

import pytest

if sys.platform == "win32":
    pytest.skip("macOS code", allow_module_level=True)

from tgvault import mac, system
from tgvault.mount import MountError

on_a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="needs a real Mac")


def gone(pid):
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize("end", ["app quits", "app is killed", "rclone dies"])
def test_keeper_cleans_up(tmp_path, end):
    folder, pid_file = tmp_path / "drive", tmp_path / "pid"
    folder.mkdir()
    fake_rclone = ["sh", "-c", f"echo $$ > '{pid_file}'; exec sleep 60"]
    app = (f"import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-m', 'tgvault.keeper', *{[str(folder), *fake_rclone]!r}],"
           "stdin=subprocess.PIPE); print(p.pid, flush=True); sys.stdin.readline(); p.stdin.close(); p.wait()")
    p = subprocess.Popen([sys.executable, "-c", app], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    keeper = int(p.stdout.readline())
    while not (pid_file.exists() and pid_file.read_text().strip()):
        time.sleep(0.05)
    rclone = int(pid_file.read_text())
    if end == "app quits":
        p.stdin.write("\n")
        p.stdin.flush()
    elif end == "app is killed":
        p.kill()
    else:
        os.kill(rclone, signal.SIGKILL)
    assert gone(rclone)
    for _ in range(50):
        if not folder.exists():
            break
        time.sleep(0.1)
    assert not folder.exists()          # an empty folder left behind would look like the drive
    p.kill()
    p.wait()
    assert gone(keeper)


def test_only_one_instance(tmp_path):
    with (tmp_path / "lock").open("a") as f:
        mac.lock_file(f)
        code = ("import sys; from tgvault import mac; f = open(sys.argv[1], 'a')\n"
                "try: mac.lock_file(f)\nexcept OSError: sys.exit(7)")
        assert subprocess.run([sys.executable, "-c", code, str(tmp_path / "lock")]).returncode == 7


def test_private_home_folder(tmp_path):
    old = os.umask(0o022)
    try:
        mac.prepare(tmp_path)
        (tmp_path / "app.url").write_text("secret")
        assert tmp_path.stat().st_mode & 0o777 == 0o700
        assert (tmp_path / "app.url").stat().st_mode & 0o077 == 0
    finally:
        os.umask(old)


def test_finder_files():
    assert all(map(mac.keep_local, ["/a/.DS_Store", "/a/._photo.jpg", "/._x"]))
    assert not any(map(mac.keep_local, ["/a/photo.jpg", "/.env", "/._dir/photo.jpg", "/a/_x"]))


def test_drive_folder_rules(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(mac, "find_rclone", lambda home: "/bin/false")
    m = mac.Mount(tmp_path, "http://127.0.0.1:1/")
    with pytest.raises(MountError):
        m.check("/etc")
    m.check(m.default_place())
    place = tmp_path / "Golder"
    place.mkdir()
    (place / "my file").write_text("x")
    with pytest.raises(MountError, match="has files in it"):        # never hide the user's own files
        asyncio.run(m.start(str(place)))
    assert (place / "my file").exists()
    (place / "my file").unlink()
    with pytest.raises(MountError, match="rclone stopped"):
        asyncio.run(m.start(str(place)))
    assert not m.alive
    monkeypatch.setattr(mac, "find_rclone", lambda home: None)
    with pytest.raises(MountError, match="install-mac.sh"):
        asyncio.run(m.start(str(place)))


def test_start_at_login(tmp_path, monkeypatch):
    monkeypatch.setattr(mac, "AGENT", tmp_path / "LaunchAgents/tgvault.plist")
    monkeypatch.setattr(mac, "APP", tmp_path / "tgvault.app")
    assert not system.autostart_on()
    system.set_autostart(True)
    assert plistlib.loads(mac.AGENT.read_bytes())["ProgramArguments"][-1] == "--tray" and system.autostart_on()
    (tmp_path / "tgvault.app").mkdir()
    system.set_autostart(True)
    assert plistlib.loads(mac.AGENT.read_bytes())["ProgramArguments"][:2] == ["/usr/bin/open", "-g"]
    system.set_autostart(False)
    system.set_autostart(False)
    assert not system.autostart_on()


@on_a_mac
def test_keychain(tmp_path):
    home, key = tmp_path / 'it"s a home', os.urandom(32)
    with pytest.raises(OSError):
        mac.load_key(home)
    try:
        mac.save_key(home, key)
        assert mac.load_key(home) == key
        mac.save_key(home, key[::-1])                               # replacing works too
        assert mac.load_key(home) == key[::-1]
    finally:
        mac.forget_key(home)
    with pytest.raises(OSError):
        mac.load_key(home)
