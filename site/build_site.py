#!/usr/bin/env python3
"""Assemble the GitHub Pages artifact: marketing site at /, React portal preview at /portal/.

Stdlib only. Used by .github/workflows/pages.yml and runnable locally:

    python site/build_site.py --out _site --site-url http://localhost:8080/
    cd _site && python -m http.server 8080

What it does
  * copies site/ (minus README, build/dev scripts) to --out
  * fills __SITE_URL__ / __APP_URL__ / __APP_HOST__ placeholders
  * keeps <!--app-->..<!--/app--> blocks only when --app-url is given, and
    <!--noapp-->..<!--/noapp--> blocks only when it is not (so the page never links to
    an app that is not deployed)
  * writes sitemap.xml, appends it to robots.txt, writes CNAME when --cname is given
  * optionally mounts a built React portal under /portal/ with a directory index per
    client-side route, so refresh and deep links work on static hosting
  * fails the build on broken local links or leftover placeholders
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
EXCLUDE = {"README.md", "build_site.py", "make_og.py"}

# Static client-side routes of the portal (frontend/src/App.jsx). Each gets its own
# index.html so GitHub Pages serves the SPA instead of the site 404.
PORTAL_ROUTES = [
    "login", "signup", "docs", "app", "app/projects", "app/coverage",
    "app/waveform", "app/templates", "app/workspaces", "app/ci", "app/reports",
]

APP_BLOCK = re.compile(r"<!--app-->(.*?)<!--/app-->", re.S)
NOAPP_BLOCK = re.compile(r"<!--noapp-->(.*?)<!--/noapp-->", re.S)
PLACEHOLDER = re.compile(r"__(?:SITE_URL|APP_URL|APP_HOST)__")


def render(text: str, site_url: str, app_url: str) -> str:
    if app_url:
        text = APP_BLOCK.sub(r"\1", text)
        text = NOAPP_BLOCK.sub("", text)
    else:
        text = APP_BLOCK.sub("", text)
        text = NOAPP_BLOCK.sub(r"\1", text)
    host = urlparse(app_url).netloc if app_url else ""
    return (
        text.replace("__SITE_URL__", site_url)
        .replace("__APP_URL__", app_url)
        .replace("__APP_HOST__", host)
    )


class _Refs(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.refs: list[str] = []

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k in ("href", "src") and v:
                self.refs.append(v)


def check(out: Path, site_url: str) -> list[str]:
    problems: list[str] = []
    for html in out.rglob("*.html"):
        rel = html.relative_to(out)
        if rel.parts and rel.parts[0] == "portal":
            continue  # built by Vite; not ours to lint
        text = html.read_text(encoding="utf-8")
        if PLACEHOLDER.search(text) or "<!--app-->" in text or "<!--noapp-->" in text:
            problems.append(f"{rel}: unresolved template placeholder")
        parser = _Refs()
        parser.feed(text)
        for ref in parser.refs:
            u = urlparse(ref)
            if u.scheme in ("http", "https", "mailto", "tel", "data") or ref.startswith("#"):
                continue
            if ref.startswith(site_url):
                ref = ref[len(site_url):]
            if not ref or u.scheme:
                continue
            target = (out / u.path.lstrip("/")) if u.path.startswith("/") else (html.parent / u.path)
            if target.is_dir():
                target = target / "index.html"
            if not target.exists():
                problems.append(f"{rel}: broken local reference {ref!r}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="_site")
    ap.add_argument("--site-url", required=True, help="Absolute public URL of the site root, e.g. https://example.org/ChipSutra/")
    ap.add_argument("--app-url", default="", help="URL of the hosted app. Leave empty to show 'Get started' instead of 'Launch app'.")
    ap.add_argument("--cname", default="", help="Custom domain to write to CNAME")
    ap.add_argument("--portal", default="", help="Directory with the built React portal to mount at /portal/")
    args = ap.parse_args()

    site_url = args.site_url.rstrip("/") + "/"
    out = Path(args.out).resolve()
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(HERE, out, ignore=lambda _d, names: [n for n in names if n in EXCLUDE or n == "__pycache__"])

    for html in out.glob("*.html"):
        html.write_text(render(html.read_text(encoding="utf-8"), site_url, args.app_url), encoding="utf-8", newline="\n")

    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{site_url}</loc></url>\n</urlset>\n",
        encoding="utf-8",
    )
    robots = out / "robots.txt"
    body = robots.read_text(encoding="utf-8").rstrip("\n") if robots.exists() else "User-agent: *\nAllow: /"
    # The portal preview is a login-gated app; keep it out of search results.
    if args.portal and "Disallow: /portal/" not in body:
        body += "\nDisallow: /portal/"
    robots.write_text(f"{body}\nSitemap: {site_url}sitemap.xml\n", encoding="utf-8")

    if args.cname:
        (out / "CNAME").write_text(args.cname.strip() + "\n", encoding="utf-8")

    if args.portal:
        src = Path(args.portal)
        if not (src / "index.html").exists():
            print(f"portal build not found at {src}", file=sys.stderr)
            return 2
        dest = out / "portal"
        shutil.copytree(src, dest)
        shell = (dest / "index.html").read_bytes()
        for route in PORTAL_ROUTES:
            d = dest / route
            d.mkdir(parents=True, exist_ok=True)
            (d / "index.html").write_bytes(shell)
        (dest / ".nojekyll").touch()

    (out / ".nojekyll").touch()

    problems = check(out, site_url)
    if problems:
        print("site check failed:", *problems, sep="\n  - ", file=sys.stderr)
        return 1
    n = sum(1 for _ in out.rglob("*") if _.is_file())
    print(f"site ok: {n} files -> {out} (site={site_url}, app={args.app_url or 'none'}, portal={'yes' if args.portal else 'no'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
