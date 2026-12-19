FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir -U yt-dlp

WORKDIR /app
COPY app.py index.html /app/

ENV VDL_HOSTED=1 \
    VDL_DIR=/tmp/vdl \
    PYTHONUNBUFFERED=1

RUN mkdir -p /tmp/vdl
EXPOSE 7860

CMD ["python3", "/app/app.py"]
