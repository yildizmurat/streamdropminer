---
tags: [platform, steam, youtube, facebook]
updated: 2026-12-29
---

# Steam, YouTube ve Facebook Gaming

← [[Platformlar Özeti]]

## Steam Yayın
- **Dosya:** `dropminer/providers/steam.py` (`tier: watchlist`)
- **Giriş:** `steamLoginSecure` + `sessionid`. Oturum yaklaşık 24 saat sürer; `steamRefresh_steam` çerezi de alındıysa program bitmeden 2 saat önce `login.steampowered.com/jwt/refresh` ile yeniler.
- **Kitaplık okuma:** `dropminer/steam_library.py`. Hesap: `steamLoginSecure` içindeki anahtarla `IPlayerService/GetOwnedGames` (yaklaşık 24 saat geçerli). Bilgisayar: `libraryfolders.vdf` + `appmanifest_*.acf`, giriş istemez. Herkese açık profil: [[Steam Profilinden Oyun Okuma]].
- **İzleme:** `getbroadcastmpd` + `heartbeat` (`400` gelirse MPD yeniler) + HLS `HEAD`. Trend yayınlar + `steam_watch_ids`. Ödüller otomatik Steam envanterine düşer.

## YouTube Gaming
- **Dosya:** `dropminer/providers/youtube.py` (`tier: watchlist`)
- **Giriş:** `SID` / `SAPISID` / `__Secure-3PAPISID` çerezleri. *(Google gömülü tarayıcı girişini engelleyebileceği için eklentiyle tek tıkla aktarım önerilir.)*
- **İzleme:** `youtube_watch_channels` (`@handle`, `watch?v=`, `youtu.be/`, `live/`, `channel/UC...`) üzerinden `ytInitialPlayerResponse` + `playback`/`watchtime` ping + HLS `HEAD`.

## Facebook Gaming (`fb.gg`)
- **Dosya:** `dropminer/providers/facebook.py` (`tier: watchlist`)
- **Giriş:** `c_user` ve `xs` çerezleri.
- **İzleme:** `facebook_watch_channels` listesi için `kick_browser_worker.py` (`--cookie-origin https://www.facebook.com/ --default-domain .facebook.com`) üzerinden masaüstünde sessiz `PyQt6-WebEngine` işçisi (medya parçaları engelli).

> [!warning] Bilinen Kısıt (Facebook Gaming)
> Meta bağımsız Facebook Gaming Drops / Level Up API'lerini kapatmıştır ve düz `httpx` isteklerine `HTTP 400` döndürür. Bu nedenle ekransız (headless / WebEngine'siz) ortamda çalışmaz; yalnızca masaüstünde takip listesi olarak izler.
