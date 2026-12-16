---
tags: [platform, vkvideo, bilibili, douyu]
updated: 2026-12-17
---

# VK Video Live, Bilibili ve Douyu

← [[Platformlar Özeti]]

## VK Video Live (eski VK Play Live)
- **Dosya:** `dropminer/providers/vkvideo.py` (`tier: drops_live`)
- **Doğrulama:** `GET https://api.live.vkvideo.ru/v1/user/current` (Cookie veya Bearer token).
- **Yayın bilgisi:** `GET https://api.live.vkvideo.ru/v1/blog/{slug}/public_video_stream` (`isOnline`, `count.viewers`, `category`, `user`, `data[].playerUrls[]`).
- **Keşif:** Ana sayfadaki başlığında `drops` / `дропс` geçen yayınlar + `vkvideo_watch_channels`.
- **İzleme:** En düşük kalite HLS `HEAD`. Ödül sayfası: https://live.vkvideo.ru/app/drops

## Bilibili Live
- **Dosya:** `dropminer/providers/bilibili.py` (`tier: watchlist`)
- **Doğrulama:** `GET https://api.bilibili.com/x/web-interface/nav` (`SESSDATA`, isteğe bağlı `bili_jct`).
- **Oda kontrolü:** `GET https://api.live.bilibili.com/room/v1/Room/get_info?room_id={id}` (`live_status == 1`).
- **İzleme:** `Room/playUrl?cid={id}&qn=80&platform=h5` üzerinden HLS `HEAD` (`bilibili_watch_rooms`).

## Douyu
- **Dosya:** `dropminer/providers/douyu.py` (`tier: watchlist`)
- **Giriş:** `acf_auth` / `acf_uid` içeren Cookie başlığı.
- **Oda kontrolü:** Resmi açık `GET https://open.douyucdn.cn/api/RoomApi/room/{id}` (`room_status == "1"`).
- **İzleme:** `douyu_watch_rooms` listesindeki odalarda düşük kotalı canlı yoklama.
