"""Command line: `saved-to-claude` runs the MCP server; subcommands help test without Claude."""

from __future__ import annotations

import argparse
import json
import sys


def main() -> None:
    ap = argparse.ArgumentParser(prog="saved-to-claude",
                                 description="Bring your 'claude' collection into Claude.")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the MCP server over stdio (default)")
    sub.add_parser("status", help="show configuration")
    sc = sub.add_parser("set-collection", help="save a TikTok / Instagram collection link")
    sc.add_argument("url")
    ck = sub.add_parser("set-cookies", help="browser to read login cookies from, or a cookies.txt")
    ck.add_argument("browser_or_file")
    lg = sub.add_parser("login", help="log in to TikTok / Instagram in a browser window (once)")
    lg.add_argument("platform", nargs="?", default="all", choices=["all", "tiktok", "instagram"])
    sub.add_parser("check", help="list new videos in the collection(s)")
    gv = sub.add_parser("get", help="download + process one video, print the result")
    gv.add_argument("url")
    args = ap.parse_args()

    if args.cmd in (None, "serve"):
        from .server import run

        run()
        return

    from . import config as cfgmod
    from . import media, sources, state

    cfg = cfgmod.load()
    if args.cmd == "status":
        from .server import _setup_text

        print(_setup_text(cfg))
    elif args.cmd == "set-collection":
        from .server import set_collection

        print(set_collection(args.url))
    elif args.cmd == "set-cookies":
        from pathlib import Path

        from .server import set_cookies

        v = args.browser_or_file
        print(set_cookies(cookies_file=v) if Path(v).is_file() else set_cookies(browser=v))
    elif args.cmd == "login":
        from .login import login

        plats = ["tiktok", "instagram"] if args.platform == "all" else [args.platform]
        try:
            path = login(plats)
        except (RuntimeError, TimeoutError) as exc:
            sys.exit(f"Login failed: {exc}")
        finally:
            (cfgmod.data_dir() / "login.pid").unlink(missing_ok=True)
        cfg = cfgmod.load()  # re-read: the user may have changed settings meanwhile
        cfg.cookies_file, cfg.cookies_browser = str(path), None
        cfgmod.save(cfg)
        print(f"Saved login cookies to {path}")
    elif args.cmd == "check":
        done = state.load_done()
        for p, url in cfg.collections.items():
            try:
                refs = sources.list_collection(cfg, p, url)
            except sources.SourceError as exc:
                print(f"{p}: ERROR {exc}", file=sys.stderr)
                continue
            if not refs:
                print(f"{p}: {sources.EMPTY_HINT}", file=sys.stderr)
            for r in refs:
                print(("  done " if r.key in done else "  NEW  ") + f"{r.key}  {r.url}  {r.title[:60]}")
    elif args.cmd == "get":
        ref = sources.ref_from_url(args.url)
        result = media.process(cfg, ref, lambda m: print("..", m, file=sys.stderr))
        print(media.describe(result))
        print(json.dumps({"frames": len(result["frames"])}))


if __name__ == "__main__":
    main()
