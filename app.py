#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
منزّل الفيديوهات — سيرفر محلي صغير.
تشغّله على جهازك، وتفتح الصفحة من الموبايل أو اللابتوب.
التحميل بيحصل على جهازك (نفس شبكتك) فالمواقع بتقبله.
"""
import json
import mimetypes
import os
import re
import shutil
import socket
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlparse

BASE = Path(__file__).resolve().parent
DL_DIR = Path(os.environ.get("VDL_DIR") or (BASE / "downloads"))
BIN_DIR = BASE / "bin"
DL_DIR.mkdir(exist_ok=True)
BIN_DIR.mkdir(exist_ok=True)
PORT = int(os.environ.get("PORT", "8080"))
HOSTED = os.environ.get("VDL_HOSTED") == "1"
KEY = os.environ.get("VDL_KEY", "").strip()

try:
    import yt_dlp
except ImportError:
    print("محتاج مكتبة yt-dlp. شغّل:  pip install -U yt-dlp")
    sys.exit(1)

JOBS = {}
JOBS_LOCK = threading.Lock()


# ---------------------------------------------------------------- ffmpeg
def find_ffmpeg():
    """يرجّع مسار المجلد اللي فيه ffmpeg أو None."""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    for cand in (BIN_DIR / exe,):
        if cand.is_file():
            return str(BIN_DIR)
    which = shutil.which("ffmpeg")
    if which:
        return str(Path(which).parent)
    return None


def try_fetch_ffmpeg_windows():
    """على ويندوز: ينزّل ffmpeg.exe مرة واحدة جوّه مجلد bin."""
    if os.name != "nt":
        return None
    import urllib.request
    import zipfile
    url = ("https://github.com/yt-dlp/FFmpeg-Builds/releases/latest/download/"
           "ffmpeg-master-latest-win64-gpl.zip")
    try:
        print("بننزّل ffmpeg مرة واحدة بس…")
        tmp = BIN_DIR / "ffmpeg.zip"
        urllib.request.urlretrieve(url, tmp)
        with zipfile.ZipFile(tmp) as z:
            for name in z.namelist():
                if name.endswith("/bin/ffmpeg.exe") or name.endswith("/bin/ffprobe.exe"):
                    with z.open(name) as src, open(BIN_DIR / Path(name).name, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        tmp.unlink(missing_ok=True)
        if (BIN_DIR / "ffmpeg.exe").is_file():
            print("ffmpeg جاهز.")
            return str(BIN_DIR)
    except Exception as exc:  # noqa: BLE001
        print("مقدرتش أنزّل ffmpeg:", exc)
    return None


FFMPEG_DIR = find_ffmpeg()


# ---------------------------------------------------------------- helpers
def friendly_error(msg):
    m = str(msg or "")
    low = m.lower()
    if "sign in to confirm" in low or "not a bot" in low:
        return ("الموقع رفض التحميل من الشبكة اللي شغّال عليها. "
                "لو شغّال على سيرفر أو VPN، اقفل الـVPN وشغّل البرنامج على جهازك العادي.")
    if "private" in low or "login" in low or "cookies" in low:
        return "الفيديو ده محتاج تسجيل دخول أو حسّاس، فالموقع مش بيسمح بتحميله من غير حساب."
    if "unsupported url" in low:
        return "اللينك ده مش مدعوم. جرّب لينك الفيديو نفسه مش الصفحة اللي حواليه."
    if "http error 404" in low or "not found" in low:
        return "الفيديو مش موجود أو اللينك غلط."
    if "timed out" in low or "timeout" in low or "connection" in low:
        return "النت قطع أو الموقع مش بيرد. جرّب تاني."
    if "ffmpeg" in low:
        return "محتاج ffmpeg لتحويل الصوت. شغّل البرنامج تاني وهو بينزّله، أو نزّله من ffmpeg.org."
    return "مقدرتش أكمّل: " + m.split("\n")[0][:200]


def base_opts():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "nocheckcertificate": True,
        "socket_timeout": 25,
        "retries": 3,
        "geo_bypass": True,
        "restrictfilenames": False,
        "noprogress": True,
        "no_color": True,
        "concurrent_fragment_downloads": 4,
    }
    if FFMPEG_DIR:
        opts["ffmpeg_location"] = FFMPEG_DIR
    return opts


def get_info(url):
    with yt_dlp.YoutubeDL(base_opts()) as ydl:
        return ydl.extract_info(url, download=False)


def summarize(info):
    heights = set()
    for f in info.get("formats") or []:
        h = f.get("height")
        if f.get("vcodec") not in (None, "none") and h:
            heights.add(int(h))
    audio = any(f.get("acodec") not in (None, "none") for f in (info.get("formats") or []))
    return {
        "title": info.get("title") or "فيديو",
        "uploader": info.get("uploader") or info.get("channel") or "",
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "webpage_url": info.get("webpage_url") or "",
        "extractor": info.get("extractor_key") or info.get("extractor") or "",
        "heights": sorted(heights, reverse=True),
        "has_audio": bool(audio),
        "is_live": bool(info.get("is_live")),
    }


# ---------------------------------------------------------------- jobs
def _pick_file(outdir):
    best = None
    for p in outdir.iterdir():
        if p.is_file() and p.suffix.lower() not in (".part", ".ytdl", ".tmp"):
            if best is None or p.stat().st_size > best.stat().st_size:
                best = p
    return best


def run_job(job, url, mode, quality, fmt, outdir):
    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            got = d.get("downloaded_bytes") or 0
            job["status"] = "downloading"
            job["percent"] = round(got * 100.0 / total, 1) if total else 0.0
            job["speed"] = d.get("speed")
            job["eta"] = d.get("eta")
            job["size"] = total or None
        elif d.get("status") == "finished":
            job["status"] = "processing"
            job["percent"] = 100.0

    opts = base_opts()
    opts["outtmpl"] = str(outdir / "%(title).90B.%(ext)s")
    opts["progress_hooks"] = [hook]

    if mode == "audio":
        opts["format"] = "bestaudio/best"
        codec = "mp3" if fmt == "mp3" else "m4a"
        opts["postprocessors"] = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": codec,
            "preferredquality": "192" if codec == "mp3" else "0",
        }]
    else:
        q = int(quality) if str(quality).isdigit() else None
        if q:
            sel = (f"bestvideo[height<={q}][ext=mp4]+bestaudio[ext=m4a]/"
                   f"bestvideo[height<={q}]+bestaudio/best[height<={q}]/best")
        else:
            sel = "bestvideo+bestaudio/best"
        opts["format"] = sel
        opts["merge_output_format"] = "mp4"

    try:
        job["status"] = "starting"
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        path = _pick_file(outdir)
        if not path:
            raise RuntimeError("مفيش ملف اتكوّن")
        job["path"] = str(path)
        job["size"] = path.stat().st_size
        job["filename"] = path.name
        job["title"] = (info or {}).get("title") or path.stem
        job["status"] = "done"
        job["percent"] = 100.0
    except Exception as exc:  # noqa: BLE001
        job["status"] = "error"
        job["error"] = friendly_error(exc)
    finally:
        job["finished"] = time.time()


def cleanup_old(max_age=6 * 3600):
    now = time.time()
    for p in DL_DIR.iterdir():
        try:
            if p.is_dir() and now - p.stat().st_mtime > max_age:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


# ---------------------------------------------------------------- http
class Handler(BaseHTTPRequestHandler):
    server_version = "vdl/1.0"

    def log_message(self, fmt, *args):  # هادي
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            return {}

    def _allowed(self):
        if not HOSTED or not KEY:
            return True
        from urllib.parse import parse_qs
        q = parse_qs(urlparse(self.path).query)
        if q.get("k", [""])[0] == KEY:
            return "setcookie"
        cookies = self.headers.get("Cookie") or ""
        return ("vdl_key=" + KEY) in cookies

    def _gate(self):
        ok = self._allowed()
        if ok is True:
            return True
        if ok == "setcookie":
            from urllib.parse import parse_qs
            self.send_response(302)
            self.send_header("Set-Cookie", "vdl_key=%s; Path=/; HttpOnly; SameSite=Lax" % KEY)
            self.send_header("Location", "/")
            self.end_headers()
            return False
        body = ("<html dir=rtl><meta charset=utf-8><body style=\"font-family:sans-serif;padding:40px;text-align:center\">"
                "<h2>اللينك مش مظبوط</h2><p>افتح اللينك الكامل اللي جالك، فيه مفتاح الدخول.</p></body></html>").encode("utf-8")
        self.send_response(403)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return False

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            return self._json({"ok": True})
        if not self._gate():
            return
        if path in ("/", "/index.html"):
            html = (BASE / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return
        if path.startswith("/api/progress/"):
            jid = path.rsplit("/", 1)[-1]
            job = JOBS.get(jid)
            if not job:
                return self._json({"error": "مفيش تحميل بالرقم ده"}, 404)
            return self._json({k: job.get(k) for k in
                               ("status", "percent", "speed", "eta", "size", "filename", "error", "title")})
        if path.startswith("/api/file/"):
            jid = path.rsplit("/", 1)[-1]
            job = JOBS.get(jid)
            if not job or not job.get("path"):
                return self._json({"error": "الملف مش جاهز"}, 404)
            return self._serve_file(job)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._gate():
            return
        path = urlparse(self.path).path
        data = self._body()
        url = (data.get("url") or "").strip()
        if path == "/api/info":
            if not url:
                return self._json({"error": "حط اللينك الأول"}, 400)
            try:
                info = summarize(get_info(url))
                return self._json({"ok": True, "info": info})
            except Exception as exc:  # noqa: BLE001
                return self._json({"error": friendly_error(exc)}, 200)
        if path == "/api/download":
            if not url:
                return self._json({"error": "حط اللينك الأول"}, 400)
            mode = "audio" if data.get("mode") == "audio" else "video"
            quality = data.get("quality") or "best"
            fmt = data.get("format") or ("mp3" if mode == "audio" else "mp4")
            if mode == "audio" and fmt not in ("mp3", "m4a"):
                fmt = "mp3"
            cleanup_old()
            jid = uuid.uuid4().hex[:12]
            outdir = DL_DIR / jid
            outdir.mkdir(parents=True, exist_ok=True)
            job = {"id": jid, "status": "queued", "percent": 0.0, "created": time.time()}
            with JOBS_LOCK:
                JOBS[jid] = job
            threading.Thread(target=run_job,
                             args=(job, url, mode, quality, fmt, outdir),
                             daemon=True).start()
            return self._json({"ok": True, "id": jid})
        return self._json({"error": "not found"}, 404)

    def _serve_file(self, job):
        path = Path(job["path"])
        if not path.is_file():
            return self._json({"error": "الملف اتمسح"}, 404)
        size = path.stat().st_size
        title = re.sub(r'[\\/:*?"<>|]+', " ", job.get("title") or path.stem).strip() or "video"
        fname = f"{title}{path.suffix}"
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition",
                         "attachment; filename=\"download%s\"; filename*=UTF-8''%s"
                         % (path.suffix, quote(fname)))
        self.end_headers()
        with open(path, "rb") as fh:
            shutil.copyfileobj(fh, self.wfile, 256 * 1024)


def lan_ips():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return ips


def main():
    global FFMPEG_DIR
    if not FFMPEG_DIR:
        FFMPEG_DIR = try_fetch_ffmpeg_windows()
    port = PORT
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    local = f"http://localhost:{port}"
    print("=" * 52)
    print("  منزّل الفيديوهات شغّال")
    print("  على الجهاز ده:  " + local)
    for ip in lan_ips():
        print("  من الموبايل (نفس الواي فاي):  http://%s:%d" % (ip, port))
    print("  سيب الشاشة دي مفتوحة. عايز تقفله؟ اقفل الشاشة (Ctrl+C).")
    print("=" * 52)
    if not HOSTED:
        threading.Timer(1.2, lambda: webbrowser.open(local)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nقفلت. باي.")


if __name__ == "__main__":
    main()
