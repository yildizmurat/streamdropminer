---
tags: [platform, twitch]
tier: full
updated: 2026-12-28
---

# Twitch

← [[Platformlar Özeti]]

- **Dosya:** `dropminer/providers/twitch.py`
- **Giriş:** Kodla giriş (`oauth2/device`, TV istemcisi `ue6666qo983tsx6so1t0vnawi233wa`): kullanıcı kodu kendi tarayıcısında `twitch.tv/activate` sayfasında onaylar. Yedek yol, masaüstü penceresinden Android implicit OAuth (`kd1unb4b3q4t58fwlpcbzcbnm76a8fp`); Twitch bu pencereyi reddedebiliyor. *(Not: `oauth2/device` Android istemcisine `400 invalid client` döndürür. Web oturumuna, yani `auth-token` çerezine kampanya listesi verilmez.)*
- **İzleme:** `usher.ttvnw.net` üzerinden en düşük kalite HLS `.m3u8` + `.ts` parçalarına **HTTP `HEAD`** (isteğe bağlı `sendSpadeEvents` GZIP_B64).
- **Kampanyalar:** `Inventory` + `ViewerDropsDashboard` + `DropCampaignDetails`. Ödülsüz `UPCOMING` ve son 30 `EXPIRED` kampanya da korunur. Kodla girişte `dropCampaigns` boş gelir; kampanyalar drop'lu yayınlar taranarak bulunur (`_discover_campaigns`, 30 dakikada bir).
- **Abonelik Ödülleri:** `remind_sub_rewards` açıkken `fetchRewardCampaigns: True` gönderilir (hata olursa `False` yedeklenir); *Support a Streamer* kampanyaları `SubRewardReminder` olarak ayrıştırılır.
- **Ek Özellikler:**
  - `available_drops_check` (`DropsHighlightService_AvailableDrops`)
  - `auto_claim_channel_points` (`ChannelPointsContext` + `ClaimCommunityPoints`)
  - `broadcaster_languages` filtresi (`GameDirectory`)
  - Puan için takip edilen canlı kanallar (`ChannelFollows`), izleme serisi, baskın (`raid.<kanal>` konusu + `joinRaid`), isteğe bağlı ikinci kanal
  - Ödül kodları: `currentUser.notifications` içindeki `quests_viewer_reward_campaign_earned_code`
- **Kanala özel ödüller:** `_listed_live` kampanyanın yayıncı listesinin tamamına `users(ids:[…])` ile bakar (istek başına 100 kanal, 45 sn önbellek). Sıra `twitch_drop_scope`. Yayını kapalı kanalın kampanyası `viewerDropCampaigns` içinde gelmez, bu yüzden bilinenler `campaign_memory.json` dosyasında saklanır.
- **Puan için izleme bildirimi:** Yalnızca `HEAD` istekleriyle drop ilerler ama puan gelmez; hesap *Yalnızca drop* değilse dakika bildirimi de gönderilir.
- **Bağlı olmayan oyun hesabı:** Talep "tamam" dönse de ödül teslim edilmeyebilir; `_is_really_claimed` envanterden kontrol eder.

> [!warning] Aynı Hesap Uyarısı
> Madencilik sırasında aynı Twitch hesabıyla tarayıcıdan başka yayın izlemek ilerlemenin hatalı raporlanmasına veya duraklamasına yol açabilir.
