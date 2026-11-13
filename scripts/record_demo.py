"""Record the README demo GIF from a running UI (headless Chrome + DevTools protocol + ffmpeg).

    python -m teststand serve &          # UI on :8000
    python scripts/record_demo.py --out docs/demo.gif

Script: robot-collision scenario (fault, emergency stop, recovery, retest) at speed 10, a jog
from the operator console, then the batch page (latest stored batch, cycle-time and Gage R&R
studies). Needs Chrome/Chromium, ffmpeg and the `websockets` package (uvicorn[standard]).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "google-chrome",
    "chromium",
    "chromium-browser",
]


class Page:
    def __init__(self, ws: websockets.ClientConnection) -> None:
        self.ws = ws
        self.n = 0

    async def call(self, method: str, **params: object) -> dict[str, object]:
        self.n += 1
        my = self.n
        await self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == my:
                return msg

    async def js(self, expr: str) -> object:
        r = await self.call(
            "Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True
        )
        return r.get("result", {}).get("result", {}).get("value")  # type: ignore[union-attr]


async def record(url: str, frames_dir: Path, fps: float, chrome: str, port: int) -> int:
    profile = tempfile.mkdtemp(prefix="demo-chrome-")
    proc = subprocess.Popen(
        [
            chrome,
            "--headless=new",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--hide-scrollbars",
            "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader",
            "about:blank",
        ]
    )
    try:
        for _ in range(50):
            try:
                targets = json.loads(
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list").read()
                )
                page_info = next(t for t in targets if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        async with websockets.connect(
            page_info["webSocketDebuggerUrl"], max_size=100_000_000
        ) as ws:
            page = Page(ws)
            await page.call(
                "Emulation.setDeviceMetricsOverride",
                width=1440,
                height=900,
                deviceScaleFactor=1,
                mobile=False,
            )
            await page.call("Page.navigate", url=url)
            await asyncio.sleep(3)
            await page.js("localStorage.setItem('theme','isa');localStorage.setItem('view','3d')")
            await page.call("Page.navigate", url=url)  # apply the stored theme and view
            await asyncio.sleep(3)

            async def speed(x: float) -> None:
                await page.js(
                    "fetch('/api/speed',{method:'POST',headers:{'content-type':"
                    f"'application/json'}},body:JSON.stringify({{speed:{x}}})}})"
                )

            await speed(2)  # slow enough to see the pick and the collision

            count = 0

            async def grab(seconds: float) -> None:
                nonlocal count
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    t0 = time.monotonic()
                    shot = await page.call("Page.captureScreenshot", format="png")
                    (frames_dir / f"f{count:04d}.png").write_bytes(
                        base64.b64decode(shot["result"]["data"])
                    )  # type: ignore[index]
                    count += 1
                    await asyncio.sleep(max(0.0, 1 / fps - (time.monotonic() - t0)))

            # Click on a page-side timer, so the recording is already running when it starts.
            await page.js(
                "setTimeout(() => document.querySelector("
                "'#scenarios button[data-name=robot_collision]').click(), 1200); 1"
            )
            await grab(9)  # pick, collision, error held, recovery
            await speed(10)
            await grab(20)  # recovery, retest, PASS
            await speed(2)
            for cmd in ("ROBOT1:MOVE 0.35 -0.15", "ROBOT1:HOME"):  # operator console jog
                await page.js(
                    "(() => { const i = document.getElementById('console-in');"
                    f" i.value = '{cmd}'; i.dispatchEvent(new KeyboardEvent('keydown',"
                    " {key: 'Enter', bubbles: true})); return 1; })()"
                )
                await grab(3)
            await page.js("document.getElementById('view-batch').click()")
            await asyncio.sleep(1.5)
            await grab(4)  # batch result with SPC
            await page.js("document.querySelector('.tabs button[data-tab=cycle]').click()")
            await page.js("document.getElementById('cy-run').click()")
            await asyncio.sleep(25)  # the cycle study runs off camera
            await grab(3)
            await page.js("document.querySelector('.tabs button[data-tab=grr]').click()")
            await page.js(
                "(() => { const m = document.getElementById('g-mis'); m.value = '10';"
                " document.getElementById('g-run').click(); return 1; })()"
            )
            await asyncio.sleep(20)
            await grab(4)
            return count
    finally:
        proc.terminate()
        shutil.rmtree(profile, ignore_errors=True)


def to_gif(frames_dir: Path, fps: float, width: int, out: Path) -> None:
    pattern = str(frames_dir / "f%04d.png")
    palette = frames_dir / "palette.png"
    scale = f"fps={fps},scale={width}:-1:flags=lanczos"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-framerate",
            str(fps),
            "-i",
            pattern,
            "-vf",
            f"{scale},palettegen=stats_mode=diff",
            str(palette),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-framerate",
            str(fps),
            "-i",
            pattern,
            "-i",
            str(palette),
            "-lavfi",
            f"{scale}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4",
            str(out),
        ],
        check=True,
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000/")
    ap.add_argument("--out", type=Path, default=Path("docs/demo.gif"))
    ap.add_argument("--fps", type=float, default=3.0)
    ap.add_argument("--width", type=int, default=1100)
    ap.add_argument("--port", type=int, default=9340)
    args = ap.parse_args()
    chrome = next((c for c in CHROME_CANDIDATES if Path(c).exists() or shutil.which(c)), None)
    if chrome is None:
        raise SystemExit("no Chrome/Chromium found")
    with tempfile.TemporaryDirectory(prefix="demo-frames-") as tmp:
        n = asyncio.run(record(args.url, Path(tmp), args.fps, chrome, args.port))
        to_gif(Path(tmp), args.fps, args.width, args.out)
    print(f"{n} frames -> {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
