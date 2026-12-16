---
tags: [durum, sorun-giderme]
updated: 2026-12-17
---

# Sorun Giderme

← [[00 - Ana Sayfa (MOC)]] · [[Durum Notu (durum.md)]]

- **Twitch `failed integrity check` / `401`:** Masaüstü giriş penceresiyle tekrar giriş yapın (Android OAuth) veya eklentiden güncel `auth-token` aktarın.
- **Twitch ilerlemesi artmıyor:** Madencilik sırasında aynı Twitch hesabıyla tarayıcıda başka yayın izlemeyin; gerekiyorsa `AvailableDrops` doğrulamasını açın.
- **Kick `ws_hls` ilerlemiyor:** Ayarlar → Kick İzleme Modu'nu **Tarayıcı Lite** yapıp kalıcı profili açın.
- **HTTP `403` / Cloudflare / CAPTCHA:** [[Durum Notu (durum.md)]] — doğrulamayı normal tarayıcı penceresinde tamamlayıp eklentiyle oturumu yenileyin (Pi için: [[Raspberry Pi Uzaktan Yönetim]]).
- **`Başka bir örnek zaten çalışıyor` (kod `2`):** `data/lock.file` kilidi aktiftir; sistem tepsisindeki açık örneği kapatın veya `--allow-multiple` kullanın.
- **`browser-cookie3` kilit hatası:** Chrome/Edge açıkken çerez veritabanı kilitlenir; tarayıcıyı kısa süre kapatın veya eklenti / `cookies.txt` kullanın.
- **Hata ayıklama:** Ayarlar → *Hata Ayıklama JSON İndir* (`/api/debug/dump`) — tüm gizli anahtarlar maskelenir.
