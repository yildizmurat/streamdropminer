---
tags: [durum, not]
updated: 2026-12-17
---

# Durum Notu (`durum.md`)

← [[00 - Ana Sayfa (MOC)]]

> [!info] Kök dosya eşleniği
> Bu not, proje kökündeki `durum.md` dosyasının Obsidian kopyasıdır.

## Projeye Eklenmeyen Bileşenler
Aşağıdaki araç ve özellikler projeye **eklenmemiştir** (yerel/test amaçlı veya isteğe bağlı seçenek olarak da kodlanmamıştır):
- `undetected-chromedriver`
- `curl_cffi` ile TLS parmak izi taklidi (impersonation)
- CAPTCHA / Cloudflare / Turnstile doğrulamalarını otomatik atlatmaya veya çözmeye yönelik araçlar
- Chrome `.crx` eklenti yüklemesi (`PyQt6-WebEngine` tarafından yerel olarak desteklenmez)
- Eklenmeyen platformlar: Trovo, DLive, OPENREC, Rumble, TikTok LIVE, Discord Quests (ayrıntı: [[Platformlar Özeti]])

## Mevcut Mimari Durumu
- Standart `httpx`, `websockets` ve masaüstü için normal `PyQt6-WebEngine` kullanılır.
- Doğrulama sayfalarında (`HTTP 403`/`429`/`503`) `ChallengeRequiredError` fırlatılır; kullanıcı normal tarayıcı penceresinde, eklentiyle veya `cookies.txt` ile oturumu yeniler.

## Bilinen Kısıtlar
- **Facebook Gaming:** Meta merkezi Drops / Level Up API'lerini kapatmış ve düz `httpx` isteklerine `HTTP 400` döndürmektedir; yalnızca masaüstünde `PyQt6-WebEngine` ile takip listesi olarak çalışır.
- **Ekransız (Raspberry Pi) cihazlar:** Doğrulama gerektiğinde kullanıcının kendi tarayıcısında veya [[Raspberry Pi Uzaktan Yönetim|Raspberry Pi Connect / VNC]] üzerinden elle tamamlaması gerekir.
- **Canlı hesap testi bekleyenler:** Twitch `fetchRewardCampaigns`, `AvailableDrops`, `ClaimCommunityPoints`, Telegram gönderimi, Kick mini oynatıcı, `browser-cookie3` ve yeni 4 platformun girişli oturumları yalnızca birim/mock testleriyle doğrulanmıştır.
