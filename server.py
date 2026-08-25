#!/usr/bin/env python3
"""
Sdownloader - YouTube Downloader Backend
========================================
pip install fastapi uvicorn yt-dlp python-multipart

Recommended: ffmpeg (for real 1080p+)

Run locally:
    python server.py
"""

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import yt_dlp
import uvicorn

app = FastAPI(title="Sdownloader", version="2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def extract_video_id(url: str) -> Optional[str]:
    patterns = [
        r'(?:youtube\.com\/watch\?v=|youtu\.be\/|youtube\.com\/embed\/|youtube\.com\/shorts\/|youtube\.com\/live\/)([\w-]{11})',
        r'youtube\.com\/watch\?.*v=([\w-]{11})'
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    return None


def get_ydl_opts(format_type: str, quality: str, outtmpl: str):
    ffmpeg_ok = has_ffmpeg()

    base = {
        "outtmpl": outtmpl,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "nocheckcertificate": True,
    }

    if format_type == "mp3":
        if ffmpeg_ok:
            base.update({
                "format": "bestaudio/best",
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "320",
                }],
            })
        else:
            base["format"] = "bestaudio[ext=m4a]/bestaudio/best"
        return base

    if ffmpeg_ok:
        quality_map = {
            "480":  "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=480]+bestaudio/best[height<=480]",
            "720":  "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best[height<=720]",
            "1080": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]",
            "1440": "bestvideo[height<=1440][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1440]+bestaudio/best[height<=1440]",
            "2160": "bestvideo[height<=2160][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=2160]+bestaudio/best[height<=2160]",
        }
        base.update({
            "format": quality_map.get(quality, quality_map["1080"]),
            "merge_output_format": "mp4",
        })
    else:
        quality_map = {
            "480":  "best[height<=480][ext=mp4]/best[height<=480]/best[ext=mp4]/best",
            "720":  "best[height<=720][ext=mp4]/best[height<=720]/best[ext=mp4]/best",
            "1080": "best[height<=1080][ext=mp4]/best[height<=720][ext=mp4]/best[height<=720]/best[ext=mp4]/best",
            "1440": "best[height<=720][ext=mp4]/best[height<=720]/best[ext=mp4]/best",
            "2160": "best[height<=720][ext=mp4]/best[height<=720]/best[ext=mp4]/best",
        }
        base["format"] = quality_map.get(quality, quality_map["720"])

    return base


class InfoRequest(BaseModel):
    url: str


@app.get("/", response_class=HTMLResponse)
async def serve_frontend():
    index_path = Path(__file__).parent / "index.html"
    if not index_path.exists():
        return HTMLResponse("<h1>index.html not found</h1>", status_code=404)
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/api/status")
async def status():
    return {
        "status": "ok",
        "ffmpeg": has_ffmpeg(),
    }


@app.post("/api/info")
async def get_video_info(req: InfoRequest):
    url = req.url.strip()
    if not extract_video_id(url):
        raise HTTPException(status_code=400, detail="קישור לא תקין")

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "nocheckcertificate": True,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)

        thumbnails = info.get("thumbnails") or []
        thumbnail = info.get("thumbnail")
        if thumbnails:
            thumbnails = sorted(thumbnails, key=lambda t: t.get("height") or 0, reverse=True)
            thumbnail = thumbnails[0].get("url") or thumbnail

        duration = info.get("duration")
        duration_str = "—"
        if duration:
            mins, secs = divmod(int(duration), 60)
            hours, mins = divmod(mins, 60)
            duration_str = f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins}:{secs:02d}"

        return {
            "success": True,
            "id": info.get("id"),
            "title": info.get("title") or "ללא כותרת",
            "channel": info.get("uploader") or info.get("channel") or "ערוץ לא ידוע",
            "thumbnail": thumbnail,
            "duration": duration_str,
            "duration_seconds": duration,
            "url": info.get("webpage_url") or url,
            "ffmpeg": has_ffmpeg(),
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"לא הצלחתי למשוך את הפרטים: {str(e)}")


@app.get("/api/download")
async def download_video(
    url: str = Query(...),
    format: str = Query("mp4"),
    quality: str = Query("1080"),
):
    if format not in ("mp4", "mp3"):
        raise HTTPException(status_code=400, detail="format must be mp4 or mp3")
    if quality not in ("480", "720", "1080", "1440", "2160"):
        quality = "1080"

    if not extract_video_id(url):
        raise HTTPException(status_code=400, detail="קישור לא תקין")

    tmp_dir = tempfile.mkdtemp(prefix="sdwn_")
    outtmpl = os.path.join(tmp_dir, "%(title).80B.%(ext)s")
    ydl_opts = get_ydl_opts(format, quality, outtmpl)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)

            if format == "mp3" and has_ffmpeg():
                base = os.path.splitext(filename)[0]
                if os.path.exists(base + ".mp3"):
                    filename = base + ".mp3"

            if not os.path.exists(filename):
                files = sorted(Path(tmp_dir).glob("*"), key=lambda f: f.stat().st_size, reverse=True)
                if not files:
                    raise RuntimeError("הקובץ לא נוצר")
                filename = str(files[0])

        title = info.get("title") or "video"
        safe_title = re.sub(r'[^\w\s\u0590-\u05FF\-_.]', '', title)[:60].strip() or "video"
        ext = Path(filename).suffix.lstrip(".") or ("mp3" if format == "mp3" else "mp4")
        download_name = f"{safe_title}.{ext}"

        def cleanup():
            shutil.rmtree(tmp_dir, ignore_errors=True)

        bg = BackgroundTasks()
        bg.add_task(cleanup)

        media = "audio/mpeg" if ext in ("mp3", "m4a") else "video/mp4"
        return FileResponse(
            path=filename,
            filename=download_name,
            media_type=media,
            background=bg,
        )

    except Exception as e:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        msg = str(e)
        if "ffmpeg" in msg.lower() or "merging" in msg.lower():
            msg = "צריך ffmpeg לאיכות הזו. נסה 720p או התקן ffmpeg."
        return JSONResponse(status_code=500, content={"success": False, "detail": msg})


@app.get("/api/health")
async def health():
    return {"status": "ok", "ffmpeg": has_ffmpeg()}


if __name__ == "__main__":
    ff = has_ffmpeg()
    print("\n" + "=" * 50)
    print("  Sdownloader")
    print("  → http://localhost:8000")
    print(f"  ffmpeg: {'yes' if ff else 'no'}")
    print("=" * 50 + "\n")
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
