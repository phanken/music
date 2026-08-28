import os
import re
import subprocess
import threading
import time
from typing import Dict, Tuple

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

app = FastAPI(title="MusicTube Railway Audio API", version="1.0.0")

origins_raw = os.getenv("ALLOWED_ORIGINS", "https://yt.phanken.io.vn")
origins = [x.strip() for x in origins_raw.split(",") if x.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=False,
    allow_methods=["GET", "HEAD", "OPTIONS"],
    allow_headers=["*"],
)

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
CACHE_TTL = int(os.getenv("CACHE_TTL_SECONDS", "300"))
YTDLP_TIMEOUT = int(os.getenv("YTDLP_TIMEOUT_SECONDS", "25"))
RATE_LIMIT = int(os.getenv("RATE_LIMIT_PER_MINUTE", "30"))

_cache: Dict[str, Tuple[float, str]] = {}
_rate: Dict[str, Tuple[int, int]] = {}
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def check_rate_limit(request: Request) -> None:
    if RATE_LIMIT <= 0:
        return
    now_bucket = int(time.time() // 60)
    ip = client_ip(request)
    with _lock:
        bucket, count = _rate.get(ip, (now_bucket, 0))
        if bucket != now_bucket:
            bucket, count = now_bucket, 0
        count += 1
        _rate[ip] = (bucket, count)
        if count > RATE_LIMIT:
            raise HTTPException(status_code=429, detail="Quá nhiều yêu cầu. Thử lại sau ít phút.")


def yt_dlp_version() -> str:
    try:
        out = subprocess.check_output(
            ["python", "-m", "yt_dlp", "--version"],
            stderr=subprocess.STDOUT,
            timeout=8,
            text=True,
        )
        return out.strip()
    except Exception:
        return "unavailable"


def get_audio_url(video_id: str) -> str:
    now = time.time()
    with _lock:
        cached = _cache.get(video_id)
        if cached and cached[0] > now:
            return cached[1]

    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    fmt = "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio"
    cmd = [
        "python", "-m", "yt_dlp",
        "--no-playlist",
        "--no-warnings",
        "--quiet",
        "--socket-timeout", "10",
        "--extractor-retries", "2",
        "--fragment-retries", "2",
        "-f", fmt,
        "-g",
        "--",
        watch_url,
    ]

    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=YTDLP_TIMEOUT,
            text=True,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=504, detail="yt-dlp xử lý quá lâu.") from exc

    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "yt-dlp thất bại").strip().splitlines()
        message = detail[-1][:300] if detail else "yt-dlp thất bại"
        raise HTTPException(status_code=502, detail=message)

    url = ""
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("https://") or line.startswith("http://"):
            url = line
            break
    if not url:
        raise HTTPException(status_code=502, detail="Không tìm thấy URL audio hợp lệ.")

    with _lock:
        _cache[video_id] = (now + CACHE_TTL, url)
    return url


@app.get("/")
def root():
    return {"ok": True, "service": "MusicTube Railway Audio API", "health": "/health"}


@app.get("/health")
def health():
    version = yt_dlp_version()
    return JSONResponse({
        "ok": version != "unavailable",
        "yt_dlp_version": version,
        "cache_ttl_seconds": CACHE_TTL,
    })


@app.api_route("/audio", methods=["GET", "HEAD"])
def audio(request: Request, v: str = Query(..., min_length=11, max_length=11)):
    check_rate_limit(request)
    if not VIDEO_ID.fullmatch(v):
        raise HTTPException(status_code=400, detail="Video ID không hợp lệ.")
    url = get_audio_url(v)
    return RedirectResponse(
        url=url,
        status_code=302,
        headers={
            "Cache-Control": "no-store, max-age=0",
            "Pragma": "no-cache",
        },
    )
