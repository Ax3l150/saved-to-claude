"""Render docs/demo/demo.html frame by frame and encode docs/demo.gif.

Usage (from the repo root, with the dev venv):
    python docs/demo/capture.py [fps]

Needs Playwright with Edge or Chrome installed, and ffmpeg (the bundled
imageio-ffmpeg one is used if ffmpeg is not on PATH).
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "demo.gif"
FPS = int(sys.argv[1]) if len(sys.argv) > 1 else 12
WIDTH = 720  # final GIF width; frames are captured at 960x540 and scaled down


def ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def main() -> None:
    frames = Path(tempfile.mkdtemp(prefix="stc-demo-"))
    with sync_playwright() as p:
        browser = None
        for channel in ("msedge", "chrome", None):
            try:
                browser = p.chromium.launch(channel=channel)
                break
            except Exception:
                continue
        page = browser.new_page(viewport={"width": 960, "height": 540}, device_scale_factor=1)
        page.goto((HERE / "demo.html").as_uri() + "?capture")
        page.wait_for_load_state("networkidle")
        duration = page.evaluate("window.DURATION")
        total = int(duration * FPS)
        for i in range(total):
            page.evaluate(f"window.render({i / FPS})")
            page.screenshot(path=str(frames / f"{i:05d}.png"))
        browser.close()
    print(f"captured {total} frames at {FPS} fps")

    pattern = str(frames / "%05d.png")
    scale = f"scale={WIDTH}:-1:flags=lanczos"
    palette = frames / "palette.png"
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", pattern,
                    "-vf", f"{scale},palettegen=max_colors=128:stats_mode=diff", str(palette)], check=True)
    subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", pattern,
                    "-i", str(palette), "-lavfi",
                    f"{scale}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle",
                    "-loop", "0", str(OUT)], check=True)
    shutil.rmtree(frames, ignore_errors=True)
    print(f"wrote {OUT} ({OUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
