---
tags: [platform, twitch]
tier: full
updated: 2026-12-17
---

# Twitch

← [[Platformlar Özeti]]

- **Dosya:** `dropminer/providers/twitch.py`
- **Giriş:** Masaüstü tarayıcı penceresinden Android implicit OAuth (`kd1unb4b3q4t58fwlpcbzcbnm76a8fp`) veya `auth-token` çerezi (`id.twitch.tv/oauth2/validate`). *(Not: `oauth2/device` uç noktası `400 invalid client` döndürdüğü için tarayıcı OAuth kullanılır.)*
- **İzleme:** `usher.ttvnw.net` üzerinden en düşük kalite HLS `.m3u8` + `.ts` parçalarına **HTTP `HEAD`** (isteğe bağlı `sendSpadeEvents` GZIP_B64).
- **Kampanyalar:** `Inventory` + `ViewerDropsDashboard` + `DropCampaignDetails`. Ödülsüz `UPCOMING` ve son 30 `EXPIRED` kampanya da korunur.
- **Abonelik Ödülleri:** `remind_sub_rewards` açıkken `fetchRewardCampaigns: True` gönderilir (hata olursa `False` yedeklenir); *Support a Streamer* kampanyaları `SubRewardReminder` olarak ayrıştırılır.
- **Ek Özellikler:**
  - `available_drops_check` (`DropsHighlightService_AvailableDrops`)
  - `auto_claim_channel_points` (`ChannelPointsContext` + `ClaimCommunityPoints`)
  - `broadcaster_languages` filtresi (`GameDirectory`)

> [!warning] Aynı Hesap Uyarısı
> Madencilik sırasında aynı Twitch hesabıyla tarayıcıdan başka yayın izlemek ilerlemenin hatalı raporlanmasına veya duraklamasına yol açabilir.
