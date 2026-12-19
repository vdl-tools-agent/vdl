---
title: Video Downloader
emoji: ⬇️
colorFrom: purple
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# Video Downloader

A small private web app: paste a video link, pick video or audio, quality and format,
and the file downloads to whichever device has the page open.

Served by `app.py` (stdlib HTTP server + yt-dlp + ffmpeg). Access is gated by a key
passed as `?k=` and kept in a cookie.
