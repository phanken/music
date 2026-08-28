import os
import re
import subprocess
import threading
import time
from typing import Dict, Tuple

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse, Response

app = FastAPI(title="MusicTube Railway Audio API", version="1.1.0")

origins_raw = os.getenv("ALLOWED_ORIGINS", "https://yt.phanken.io.vn")
origins = [x.strip() for x in origins_raw.split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins or ["*"], allow_credentials=False,
                   allow_methods=["GET", "HEAD", "OPTIONS"], allow_headers=["*"])

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
CACHE_TTL = int(os.getenv("CACHE_TTL_SECONDS", "180"))
YTDLP_TIMEOUT = int(os.getenv("YTDLP_TIMEOUT_SECONDS", "25"))
RATE_LIMIT = int(os.getenv("RATE_LIMIT_PER_MINUTE", "60"))
UPSTREAM_TIMEOUT = float(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "20"))

_cache: Dict[str, Tuple[float, str]] = {}
_rate: Dict[str, Tuple[int, int]] = {}
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    return xff.split(",", 1)[0].strip() if xff else (request.client.host if request.client else "unknown")


def check_rate_limit(request: Request) -> None:
    if RATE_LIMIT <= 0:
        return
    bucket_now = int(time.time() // 60)
    ip = client_ip(request)
    with _lock:
        bucket, count = _rate.get(ip, (bucket_now, 0))
        if bucket != bucket_now:
            bucket, count = bucket_now, 0
        count += 1
        _rate[ip] = (bucket, count)
        if count > RATE_LIMIT:
            raise HTTPException(status_code=429, detail="Quá nhiều yêu cầu. Thử lại sau ít phút.")


def yt_dlp_version() -> str:
    try:
        return subprocess.check_output(["python", "-m", "yt_dlp", "--version"], stderr=subprocess.STDOUT,
                                       timeout=8, text=True).strip()
    except Exception:
        return "unavailable"


def clear_audio_cache(video_id: str) -> None:
    with _lock:
        _cache.pop(video_id, None)


def get_audio_url(video_id: str, force=False) -> str:
    now = time.time()
    if not force:
        with _lock:
            cached = _cache.get(video_id)
            if cached and cached[0] > now:
                return cached[1]

    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    # iOS/Safari-friendly first: M4A/AAC, then other audio as fallback.
    fmt = "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio"
    cmd = ["python", "-m", "yt_dlp", "--no-playlist", "--no-warnings", "--quiet",
           "--socket-timeout", "10", "--extractor-retries", "2", "--fragment-retries", "2",
           "-f", fmt, "-g", "--", watch_url]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=YTDLP_TIMEOUT, text=True, check=False)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=504, detail="yt-dlp xử lý quá lâu.") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "yt-dlp thất bại").strip().splitlines()
        raise HTTPException(status_code=502, detail=(detail[-1][:300] if detail else "yt-dlp thất bại"))
    url = next((x.strip() for x in result.stdout.splitlines()
                if x.strip().startswith(("https://", "http://"))), "")
    if not url:
        raise HTTPException(status_code=502, detail="Không tìm thấy URL audio hợp lệ.")
    with _lock:
        _cache[video_id] = (now + CACHE_TTL, url)
    return url


@app.get("/")
def root():
    return {"ok": True, "service": "MusicTube Railway Audio API", "version": "1.1.0", "health": "/health"}


@app.get("/health")
def health():
    version = yt_dlp_version()
    return JSONResponse({"ok": version != "unavailable", "yt_dlp_version": version,
                         "proxy_stream": True, "ios_range_support": True,
                         "cache_ttl_seconds": CACHE_TTL})


async def open_upstream(client: httpx.AsyncClient, url: str, request: Request):
    headers = {
        "User-Agent": request.headers.get("user-agent", "Mozilla/5.0"),
        "Accept": request.headers.get("accept", "*/*"),
        "Accept-Encoding": "identity",
        "Referer": "https://www.youtube.com/",
    }
    if request.headers.get("range"):
        headers["Range"] = request.headers["range"]
    req = client.build_request("GET", url, headers=headers)
    return await client.send(req, stream=True, follow_redirects=True)


@app.api_route("/audio", methods=["GET", "HEAD"])
async def audio(request: Request, v: str = Query(..., min_length=11, max_length=11)):
    check_rate_limit(request)
    if not VIDEO_ID.fullmatch(v):
        raise HTTPException(status_code=400, detail="Video ID không hợp lệ.")

    timeout = httpx.Timeout(UPSTREAM_TIMEOUT, connect=10.0)
    client = httpx.AsyncClient(timeout=timeout)
    upstream = None
    try:
        url = get_audio_url(v)
        upstream = await open_upstream(client, url, request)
        # Temporary Google media URLs can expire. Refresh once before replying.
        if upstream.status_code in (401, 403, 404, 410):
            await upstream.aclose()
            clear_audio_cache(v)
            url = get_audio_url(v, force=True)
            upstream = await open_upstream(client, url, request)

        if upstream.status_code >= 400:
            status = upstream.status_code
            await upstream.aclose()
            await client.aclose()
            raise HTTPException(status_code=502, detail=f"Nguồn audio trả lỗi HTTP {status}.")

        out_headers = {
            "Accept-Ranges": upstream.headers.get("accept-ranges", "bytes"),
            "Cache-Control": "no-store, max-age=0",
            "X-Content-Type-Options": "nosniff",
        }
        for name in ("content-range", "content-length", "etag", "last-modified"):
            if upstream.headers.get(name):
                out_headers[name.title()] = upstream.headers[name]
        content_type = upstream.headers.get("content-type", "audio/mp4")

        if request.method == "HEAD":
            status = upstream.status_code
            await upstream.aclose()
            await client.aclose()
            return Response(status_code=status, media_type=content_type, headers=out_headers)

        async def body():
            try:
                async for chunk in upstream.aiter_raw():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        # Preserve 206 Partial Content for Safari byte-range requests.
        return StreamingResponse(body(), status_code=upstream.status_code,
                                 media_type=content_type, headers=out_headers)
    except HTTPException:
        if upstream is not None and not upstream.is_closed:
            await upstream.aclose()
        await client.aclose()
        raise
    except Exception as exc:
        if upstream is not None and not upstream.is_closed:
            await upstream.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"Không thể proxy audio: {str(exc)[:180]}") from exc
