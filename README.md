# MusicTube Railway Audio API

API nhỏ chạy `yt-dlp` trên Railway để web MusicTube ở DirectAdmin không cần `exec()`.

## Deploy Railway

1. Tạo project/service mới trên Railway.
2. Upload/import toàn bộ thư mục này.
3. Railway sẽ build bằng `Dockerfile`.
4. Trong **Networking**, tạo Public Domain.
5. Kiểm tra `https://TEN-SERVICE.up.railway.app/health`.
6. Nếu trả `"ok": true`, copy domain đó vào `public_html/config.php` của MusicTube V8.

### Variables tùy chọn

- `ALLOWED_ORIGINS=https://yt.phanken.io.vn`
- `CACHE_TTL_SECONDS=300`
- `YTDLP_TIMEOUT_SECONDS=25`
- `RATE_LIMIT_PER_MINUTE=30`

Nếu bạn muốn service không cold-start, tắt chế độ Serverless/Sleep trong Railway nếu gói/tài khoản hiện tại có tùy chọn đó.

## Endpoint

`GET /audio?v=VIDEO_ID`

API gọi `yt-dlp`, lấy audio phù hợp và trả HTTP 302 sang URL audio tạm thời. Không convert MP3 nên nhẹ CPU hơn.

Chỉ xử lý nội dung bạn sở hữu hoặc được phép sử dụng.
