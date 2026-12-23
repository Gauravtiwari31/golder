"""Runs a script in a page of the app, in a real browser without a window. Only where Microsoft Edge or Chrome is installed."""
import asyncio
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import aiohttp

BROWSER = next((b for b in (shutil.which("msedge"), shutil.which("google-chrome"), shutil.which("chromium"),
                            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe") if b and Path(b).exists()), None)


async def in_page(url: str, script: str):
    """What the script returns at its end, after one second for the page to start."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        browser = subprocess.Popen([BROWSER, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={d}", "--no-first-run",
                                    "--disable-extensions", "--autoplay-policy=no-user-gesture-required", "--mute-audio",
                                    "--window-size=412,915", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            told = Path(d) / "DevToolsActivePort"
            for _ in range(200):
                try:
                    if where := told.read_text().split():
                        break
                except OSError:                                     # not there yet, or the browser is just writing it
                    pass
                await asyncio.sleep(.1)
            async with aiohttp.ClientSession() as s:
                async with s.get(f"http://127.0.0.1:{where[0]}/json") as r:
                    tab = next(t for t in await r.json(content_type=None) if t["type"] == "page")
                async with s.ws_connect(tab["webSocketDebuggerUrl"], max_msg_size=0) as ws:
                    async def call(n, method, **params):
                        await ws.send_json({"id": n, "method": method, "params": params})
                        while True:
                            m = json.loads((await ws.receive(timeout=60)).data)
                            if m.get("id") == n:
                                return m["result"]
                    await call(1, "Page.navigate", url=url)
                    await asyncio.sleep(1)
                    r = await call(2, "Runtime.evaluate", expression=script, awaitPromise=True, returnByValue=True)
                    assert "exceptionDetails" not in r, r["exceptionDetails"]["exception"].get("description")
                    return r["result"].get("value")
        finally:
            if browser.poll() is None:
                browser.kill()
                await asyncio.to_thread(browser.wait, 60)
