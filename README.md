# MusicTube Railway Audio API V9

V9 proxy audio qua Railway thay vì redirect trình duyệt thẳng tới URL media tạm thời. Endpoint `/audio` chuyển tiếp HTTP `Range` và giữ mã `206 Partial Content`, phù hợp hơn với Safari/iPhone. `yt-dlp` ưu tiên M4A/AAC.

## Cập nhật Railway

Ghi đè toàn bộ repo API cũ bằng các file trong thư mục này rồi commit/push. Railway sẽ tự redeploy.

Kiểm tra `/health`. Bản mới sẽ có `"proxy_stream": true` và `"ios_range_support": true`.

Web V8 không cần đổi URL endpoint: vẫn dùng `/audio?v=VIDEO_ID`.

Chỉ xử lý nội dung bạn sở hữu hoặc được phép sử dụng.
