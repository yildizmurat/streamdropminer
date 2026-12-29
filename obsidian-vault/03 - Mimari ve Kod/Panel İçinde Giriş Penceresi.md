---
tags: [mimari, ozellik, giris]
updated: 2026-12-29
---

# Panel İçinde Giriş Penceresi

← [[00 - Ana Sayfa (MOC)]] · [[Proje Mimarisi]]

Panel başka bir cihazdan ya da Telegram'dan açıldığında veya program ekransız çalıştığında **Giriş penceresi aç** düğmesi, sitenin gerçek giriş sayfasını panelin içinde gösterir. Girişi kullanıcı yapar; doğrulama sayfalarını da kendisi tamamlar.

## Nasıl çalışır
- `dropminer/web_login.py`, programın çalıştığı cihazda geçici profille Chromium açar (ekransız Linux'ta `Xvfb` ile). Görüntü ve tuşlar `/ws/login/{platform}` üzerinden taşınır.
- Giriş tamamlanınca yalnızca o platformun çerezleri alınır, tarayıcı kapanır ve profil silinir. Şifre saklanmaz ve günlüğe yazılmaz.
- Aynı anda tek pencere açılır. Pencere hesabın kendi [[Hesap Başına Proxy ve VPN|proxy ya da VPN]] yolunu kullanır.

## Gerekenler
- Chromium, Chrome, Edge veya Brave; Raspberry Pi'de `chromium` ve `xvfb` ([[Raspberry Pi Kurulum Dosyası]] kurabilir).
- 512 MB'lık servis sınırı yeterlidir; bellek dolarsa yalnızca pencere kapanır.
- Twitch bu pencere yerine kodla giriş kullanır.
