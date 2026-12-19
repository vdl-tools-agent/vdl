#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""نسخة الموبايل: نفس البرنامج، بس بيتثبّت كأبلكيشن على الشاشة الرئيسية."""
import os
from pathlib import Path
from urllib.parse import urlparse

import app as base

BASE = Path(__file__).resolve().parent
HTML = (BASE / "index.html").read_text(encoding="utf-8")

HEAD = (
    '<link rel="manifest" href="/manifest.webmanifest">\n'
    '<meta name="theme-color" content="#6c4cf1">\n'
    '<link rel="apple-touch-icon" href="/icon-192.png">\n'
)
SW = """<script>
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').then(function () {
    document.documentElement.dataset.sw = 'registered';
  }).catch(function (e) {
    document.documentElement.dataset.sw = 'failed';
  });
}
</script>
"""
HTML = HTML.replace("</head>", HEAD + "</head>").replace("</body>", SW + "</body>")

STATIC = {
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json; charset=utf-8"),
    "/sw.js": ("sw.js", "application/javascript; charset=utf-8"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
}


class Handler(base.Handler):
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            body = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path in STATIC:
            name, ctype = STATIC[path]
            f = BASE / name
            if not f.is_file():
                return self._json({"error": "not found"}, 404)
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
            return
        return super().do_GET()


def main():
    port = int(os.environ.get("PORT", "8080"))
    srv = base.ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("=" * 52)
    print("  منزّل الفيديوهات شغّال")
    print("  افتح من المتصفح:  http://localhost:%d" % port)
    for ip in base.lan_ips():
        print("  من جهاز تاني:     http://%s:%d" % (ip, port))
    print("  سيبه شغّال. عايز تقفله؟ اقفل الشاشة.")
    print("=" * 52)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
