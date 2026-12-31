"""Installable app (PWA): manifest, service worker and offline page.

Install works from an https address (prod.bharatsteels.in) or from localhost on the server itself; browsers do not
allow it on a plain http IP address such as http://10.10.250.13:8077 (there the header shows how to add a desktop
shortcut instead). The service worker only caches the app's own static files and an offline page: work orders,
SAP data and postings always come live from the server, never from a cache."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .web import BUILD

router = APIRouter()


@router.get("/manifest.webmanifest")
def manifest(request: Request):
    from .config import settings
    plant = (settings.plant or "Chennai").title()
    data = {
        "id": "/", "name": f"BSC Production - {plant}", "short_name": "BSC Production",
        "description": "Bharat Steel (Chennai) production: sales orders to work orders, WIP and SAP postings",
        "start_url": "/?source=pwa", "scope": "/", "display": "standalone",
        "display_override": ["window-controls-overlay", "standalone"],
        "background_color": "#ffffff", "theme_color": "#061A40", "orientation": "any",
        "icons": [
            {"src": "/static/img/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/static/img/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/static/img/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "Ready for production", "url": "/ready", "icons": [{"src": "/static/img/icon-192.png", "sizes": "192x192"}]},
            {"name": "WIP / completion", "url": "/wip", "icons": [{"src": "/static/img/icon-192.png", "sizes": "192x192"}]},
            {"name": "Open SO (from SAP)", "url": "/sales/open-so", "icons": [{"src": "/static/img/icon-192.png", "sizes": "192x192"}]},
        ],
    }
    return JSONResponse(data, media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


SW = r"""/* BSC Production service worker, build __BUILD__.
   Caches only static files + an offline page. Pages and data always come from the server. */
const CACHE = "bscprod-__BUILD__";
const STATIC = ["/static/app.css?v=__BUILD__", "/static/app.js?v=__BUILD__", "/static/alpine.min.js",
                "/static/img/bsc-logo.png", "/static/img/icon-192.png", "/static/img/favicon.png", "/offline"];
self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(STATIC)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== "GET" || u.origin !== location.origin) return;          // posts and other sites: untouched
  if (u.pathname.startsWith("/static/")) {                                 // static: cache first
    e.respondWith(caches.match(r).then(hit => hit || fetch(r).then(res => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(r, copy)); }
      return res;
    })));
    return;
  }
  if (r.mode === "navigate") {                                             // pages: always live, offline page if down
    e.respondWith(fetch(r).catch(() => caches.match("/offline")));
  }
});
"""


@router.get("/sw.js")
def service_worker():
    return Response(SW.replace("__BUILD__", BUILD), media_type="application/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/offline")
def offline():
    return HTMLResponse("""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>BSC Production - offline</title>
<link rel="stylesheet" href="/static/app.css?v=""" + BUILD + """"></head>
<body style="display:flex;align-items:center;justify-content:center;min-height:100vh;background:#f4f6f8">
<div class="card" style="max-width:420px;text-align:center">
<img src="/static/img/bsc-logo.png" alt="Bharat Steel" style="height:46px"><h2>Cannot reach the server</h2>
<p class="muted">BSC Production needs the office network (or VPN) to read SAP. Check the connection and try again.</p>
<button class="btn" onclick="location.reload()">Try again</button></div></body></html>""")
