"""Build the deployable static site (GitHub Pages).

Produces a directory that can be served as-is:
    index.html              the dashboard, data baked in
    manifest.webmanifest    makes it installable on a phone
    sw.js                   offline cache
    icon-192.png/512.png    home-screen icons
    data.json               the raw scan, for anyone who wants the numbers
    .nojekyll               stop Pages mangling files
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import dashboard

APP_NAME = "Compounding Scan"
APP_DESC = ("NSE large caps ranked on multi-year filings for long-term compounding, "
            "with a planner that turns your income and habits into an allocation.")
THEME = "#0E5A61"

SHELL = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{title}</title>
<meta name="description" content="{desc}">
<meta name="theme-color" content="{theme}" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#0E1516" media="(prefers-color-scheme: dark)">
<meta name="color-scheme" content="light dark">
<link rel="manifest" href="manifest.webmanifest">
<link rel="icon" href="icon-192.png" sizes="192x192">
<link rel="apple-touch-icon" href="icon-192.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="{short}">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:type" content="website">
</head>
<body>
{body}
</body>
</html>
"""

MANIFEST = {
    "name": f"{APP_NAME} — NSE Large Caps",
    "short_name": APP_NAME,
    "description": APP_DESC,
    "start_url": ".",
    "scope": ".",
    "display": "standalone",
    "orientation": "any",
    "background_color": "#EEF2F2",
    "theme_color": THEME,
    "icons": [
        {"src": "icon-192.png", "sizes": "192x192", "type": "image/png",
         "purpose": "any"},
        {"src": "icon-512.png", "sizes": "512x512", "type": "image/png",
         "purpose": "any"},
        {"src": "icon-512.png", "sizes": "512x512", "type": "image/png",
         "purpose": "maskable"},
    ],
}

# Network-first so a phone always prefers today's numbers, but falls back to the
# cached copy when offline — stale data is better than a dead page, and the
# page itself warns when what it is showing has gone old.
SW = """const CACHE = "compounding-scan-%(stamp)s";
const ASSETS = ["./", "index.html", "manifest.webmanifest",
                "icon-192.png", "icon-512.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(ASSETS))
    .then(() => self.skipWaiting()).catch(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  if (e.request.method !== "GET") return;
  e.respondWith(
    fetch(e.request)
      .then(res => {
        const copy = res.clone();
        caches.open(CACHE).then(c => c.put(e.request, copy)).catch(() => {});
        return res;
      })
      .catch(() => caches.match(e.request).then(r => r || caches.match("index.html")))
  );
});
"""

ROBOTS = "User-agent: *\nAllow: /\n"


def _icons(out: Path) -> None:
    """Write the app icons, generating them only if they are not already there.

    Committed to the repo so CI needs no image library.
    """
    src = Path(__file__).parent / "assets"
    for name in ("icon-192.png", "icon-512.png"):
        if (src / name).exists():
            shutil.copyfile(src / name, out / name)


def build(res: dict, outdir: str | Path = "site") -> Path:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)

    body = dashboard.write(res, out / "_body.html", standalone=False).read_text("utf-8")
    (out / "_body.html").unlink()
    (out / "index.html").write_text(SHELL.format(
        title=f"{APP_NAME} — NSE Large Caps", desc=APP_DESC,
        theme=THEME, short=APP_NAME, body=body), encoding="utf-8")

    (out / "manifest.webmanifest").write_text(
        json.dumps(MANIFEST, indent=2), encoding="utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    (out / "sw.js").write_text(SW % {"stamp": stamp}, encoding="utf-8")
    (out / "robots.txt").write_text(ROBOTS, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    (out / "data.json").write_text(
        json.dumps(dashboard.build_payload(res), indent=1), encoding="utf-8")
    _icons(out)
    return out
