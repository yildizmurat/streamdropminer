---
tags: [durum, yapilacaklar]
updated: 2026-12-17
---

# Yapılacaklar ve Fikirler

← [[00 - Ana Sayfa (MOC)]]

## Kısa Vadeli
- [ ] https://github.com/yildizmurat/streamdropminer/wiki/_new adresinden ilk wiki sayfasını bir kez kaydet ve `docs/wiki/*.md` dosyalarını `streamdropminer.wiki.git` deposuna push et.
- [ ] Gerçek hesaplarla canlı doğrula:
  - [ ] Twitch `fetchRewardCampaigns`, `AvailableDrops`, `ClaimCommunityPoints`
  - [ ] Kick `browser_lite` mini oynatıcı ve kalıcı profil
  - [ ] Telegram bot bildirim gönderimi
  - [ ] VK Video Live, Bilibili, Douyu, Facebook Gaming (masaüstü) girişli akışlar
- [ ] İsteğe bağlı: GitHub repo görünürlüğünü kontrol et (`Public` / `Private`).

## Geliştirme Fikirleri
- [ ] `ChallengeRequiredError` / `401` alındığında Telegram/Discord'a tek seferlik bildirim + oturum yenilenince otomatik devam (`auto-resume`) + `429` artan bekleme (`exponential backoff`).
- [ ] `.github/workflows/release.yml` içindeki Node 20 uyarı veren action sürümlerini güncelle.
- [ ] `FacebookGamingProvider.get_watch_mode_label()` içinde `--headless` bayrağını doğrudan göster.
- [x] `v1.1.0` etiketle, derle ve GitHub Releases'te yayınla.
- [x] `durum.md` oluştur.
- [x] Çift dilli `README.md` ve `docs/wiki/` hazırla.
