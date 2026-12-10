"""One-time login in a real browser window, so no cookie export is needed.

Opens the Edge / Chrome already installed on the machine (via Playwright) with
a dedicated profile in ~/.saved-to-claude/browser-profile. The user logs in to
TikTok / Instagram by hand; we then save only those sites' cookies to
~/.saved-to-claude/cookies.txt (Netscape format, read by yt-dlp and gallery-dl).
The password is typed into the real site and never seen by this tool.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from .config import data_dir

SITES = {
    "tiktok": ("https://www.tiktok.com/login", "tiktok.com"),
    "instagram": ("https://www.instagram.com/accounts/login/", "instagram.com"),
}


def logged_in_platforms(cookies_file: str | None) -> set[str]:
    """Which platforms have a session cookie in a Netscape cookies.txt (no network call)."""
    if not cookies_file or not Path(cookies_file).is_file():
        return set()
    found = set()
    for line in Path(cookies_file).read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split("\t")
        if len(parts) >= 7 and parts[5] == "sessionid" and parts[6].strip():
            for plat, (_, domain) in SITES.items():
                if parts[0].lstrip(".").endswith(domain):
                    found.add(plat)
    return found


def _logged_in(cookies: list[dict], domain: str) -> bool:
    return any(c["name"] == "sessionid" and c["value"] and c["domain"].lstrip(".").endswith(domain)
               for c in cookies)


def _write_netscape(cookies: list[dict], path: Path) -> None:
    domains = tuple(d for _, d in SITES.values())
    lines = ["# Netscape HTTP Cookie File", "# Written by saved-to-claude. Do not share this file."]
    for c in cookies:
        if not c["domain"].lstrip(".").endswith(domains):
            continue
        domain = c["domain"] if c["domain"].startswith(".") else "." + c["domain"]
        expires = int(c["expires"]) if c.get("expires", -1) and c["expires"] > 0 else 0
        lines.append("\t".join([domain, "TRUE", c.get("path") or "/",
                                "TRUE" if c.get("secure") else "FALSE",
                                str(expires), c["name"], c["value"]]))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def login(platforms: list[str], timeout: int = 600, say=lambda m: print(m, file=sys.stderr)) -> Path:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    profile = data_dir() / "browser-profile"
    out = data_dir() / "cookies.txt"
    with sync_playwright() as p:
        ctx, last = None, None
        for channel in ("msedge", "chrome", None):  # installed browsers first, then Playwright's own
            try:
                ctx = p.chromium.launch_persistent_context(
                    str(profile), channel=channel, headless=False, no_viewport=True,
                    ignore_default_args=["--enable-automation"],
                    args=["--disable-blink-features=AutomationControlled"])
                break
            except Exception as exc:
                last = exc
        if ctx is None:
            raise RuntimeError("No Edge or Chrome found. Install one, or run "
                               f"`python -m playwright install chromium`. ({last})")
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            for plat in platforms:
                url, domain = SITES[plat]
                if _logged_in(ctx.cookies(), domain):
                    say(f"{plat}: already logged in.")
                    continue
                page.goto(url)
                say(f"{plat}: log in in the browser window that just opened...")
                deadline = time.time() + timeout
                while not _logged_in(ctx.cookies(), domain):
                    if time.time() > deadline:
                        raise TimeoutError(f"{plat}: no login within {timeout // 60} minutes.")
                    if page.is_closed():
                        raise RuntimeError("The browser window was closed before logging in.")
                    page.wait_for_timeout(1500)
                say(f"{plat}: logged in.")
            page.wait_for_timeout(2000)  # let the site set its remaining cookies
            _write_netscape(ctx.cookies(), out)
        except PlaywrightError as exc:
            if "closed" in str(exc).lower():
                raise RuntimeError("The browser window was closed before the login finished. "
                                   "Run login again and keep the window open until it closes itself.") from None
            raise
        finally:
            try:
                ctx.close()
            except PlaywrightError:
                pass
    return out
