---
tags: [durum, yapilacaklar]
updated: 2026-12-29
---

# Yapılacaklar ve Fikirler

← [[00 - Ana Sayfa (MOC)]]

## Kısa Vadeli
- [ ] https://github.com/yildizmurat/streamdropminer/wiki/_new adresinden ilk wiki sayfasını bir kez kaydet ve `docs/wiki/*.md` dosyalarını `streamdropminer.wiki.git` deposuna push et.
- [ ] Gerçek hesaplarla canlı doğrula:
  - [ ] Twitch `fetchRewardCampaigns`, `AvailableDrops`, `ClaimCommunityPoints`
  - [ ] Kick `browser_lite` mini oynatıcı ve kalıcı profil
  - [ ] Telegram bot bildirim gönderimi
  - [ ] Steam oturumunun kendiliğinden yenilenmesi ve hesaptan kitaplık okuma
  - [ ] Kendi alan adıyla Cloudflare tüneli
  - [x] Telegram Mini App'i gerçek Telegram'da aç
  - [ ] Panel içindeki pencereden gerçek bir hesapla girişi tamamla
  - [x] Gerçek bir proxy ve WireGuard sunucusuyla hesap başına IP
  - [ ] Ücretli bir VPN hizmetinin `.conf` dosyasıyla hesap başına IP
  - [x] Twitch'te iki kanal birden (tek yayın sayılıyor)
  - [ ] Kick'te iki kanal birden; Twitch'te oyunları sırayla izleme
  - [ ] Steam Web API anahtarıyla tam liste
  - [ ] Kick puan bakiyesi, takip edilen kanallar ve günlük ödül
  - [ ] Twitch baskın, izleme serisi ve ikinci kanal
  - [ ] Gerçek bir kimlik sağlayıcıyla OIDC girişi, ntfy ve JSON webhook
  - [ ] SOOP envanterinden ve VK Video Live'dan otomatik ödül alma, VK izleme sinyali
  - [ ] VK Video Live, Bilibili, Douyu, Facebook Gaming (masaüstü) girişli akışlar
- [ ] İsteğe bağlı: GitHub repo görünürlüğünü kontrol et (`Public` / `Private`).

## Geliştirme Fikirleri
- [x] (Python) `ChallengeRequiredError` / `401` alındığında Telegram/Discord'a tek seferlik bildirim + oturum yenilenince otomatik devam (`auto-resume`) + `429` artan bekleme (`exponential backoff`).
- [ ] Aynı duraklat / bildir / devam et akışını Android yerel motoruna (`LocalMinerEngine.kt`) taşı.
- [ ] `.github/workflows/release.yml` depoda yok, bu yüzden hazır paketler otomatik oluşmuyor; geri konacaksa Node 20 uyarısı veren action sürümlerini de güncelle.
- [x] `FacebookGamingProvider.get_watch_mode_label()` içinde `--headless` bayrağını doğrudan göster.
- [ ] Android yerel motoruna Twitch canlı bildirimlerini, birden çok hesabı, en düşük kaliteyi ve SOOP/VK ödül almayı taşı.
- [ ] Hesap başına OpenVPN desteği (şu an yalnızca WireGuard).
- [ ] Programın kendi iletilerini (durum, günlük, bildirim) 8 dile çevir; şu an yalnızca panel çevrili, iletiler Türkçe.
- [x] `v1.1.0` etiketle, derle ve GitHub Releases'te yayınla.
- [x] `durum.md` oluştur.
- [x] Çift dilli `README.md` ve `docs/wiki/` hazırla.
