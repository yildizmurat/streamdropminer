---
tags: [platform, kick]
tier: full
updated: 2026-12-17
---

# Kick

← [[Platformlar Özeti]]

- **Dosya:** `dropminer/providers/kick.py`, `dropminer/desktop/kick_browser_worker.py`
- **Giriş:** `session_token` + çerezler (`kick.com/api/v1/user` ile doğrulama).
- **Kampanya & Ödül:** `web.kick.com/api/v1/drops/{campaigns,progress,claim}`. Katılımcı kanalların avatarları (`allowed_channels`) saklanır ve kuyruk modalında gösterilir.
- **Abonelik Ödülleri:** `rule.id != 1` veya abonelik/hediye anahtar kelimesi içeren kampanyalar boşa izlenmez, `SubRewardReminder` listesine alınır.
- **İzleme Modları:**
  1. `ws_hls` (varsayılan): `wss://websockets.kick.com/viewer/v1/connect` + `channel_handshake` + `ping` + `tracking.user.watch.livestream` + en düşük HLS `HEAD`.
  2. `browser_lite` (masaüstü yedek): Sessiz `PyQt6-WebEngine` işçisi. Seçenekler:
     - Tarayıcı videoyu her zaman engeller (H.264 çözemez); **En düşük kalite** seçiliyse videoyu program HLS ile indirir
     - `kick_browser_enforce_mute`
     - `kick_browser_hide_player`
     - `kick_browser_mini_player` (400×225 her zaman üstte)
     - `kick_browser_persistent_profile` (`data/browser_profile/kick`)
- **Drop Kapsamı (`kick_drop_scope`):** `all`, `streamers_first`, `streamers_only`, `general_only`.
- **Oyun Değişimi Tespiti:** 75 sn'de bir `v2/channels/{slug}` yenilenir; yayıncı başka oyuna geçtiyse kanal otomatik değiştirilir.
- **Puanlar ve takip edilenler:** `kick.com/api/v2/channels/{slug}/points`, `kick.com/api/v2/channels/followed`.
- **Günlük ödül (deneysel, kapalı gelir):** `web.kick.com/api/v1/gamification/challenges` ve `…/{id}/claim`. Kick bunu otomatikleştiren hesapları yasaklayabilir.

> [!warning] Gerçek hesapla denenmedi
> Puan, takip listesi ve günlük ödül yanıtlarının alanları girişli bir hesapla doğrulanmadı.
