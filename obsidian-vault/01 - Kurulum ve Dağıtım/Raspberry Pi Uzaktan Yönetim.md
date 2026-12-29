---
tags: [kurulum, raspberry-pi]
updated: 2026-12-29
---

# Raspberry Pi Uzaktan Yönetim

← [[00 - Ana Sayfa (MOC)]] · [[Kurulum]]

> [!tip] Bir şey çalışmıyorsa
> Önce [[Hata Denetimi]]: botta `/denetim`, panelde **Ayarlar → Sistem** ya da cihazda `--check`.

## Önerilen Kurulum
1. `sudo ./deploy/install-raspberrypi.sh` çalıştırın; şifre, Telegram ve Steam seçeneklerini sorar ([[Raspberry Pi Kurulum Dosyası]]). Program boştayken yaklaşık 60–90 MB bellek kullanır.
2. Hesapları panelden ekleyin: [[Panel İçinde Giriş Penceresi]].
3. Ev dışından erişim için modemden port açmak yerine **Tailscale** / **WireGuard** kullanın ya da cloudflared kurup `SDM_REMOTE_ACCESS=true` ekleyin (Cloudflare Tunnel, panel şifresi zorunlu).

## Oturum Yenileme / Doğrulama Akışı
- **Her yerden:** Paneli tünel adresinden ya da [[Telegram Botu ve Mini App|Telegram Mini App]] ile açıp giriş penceresinden oturumu yenileyin. Sayfa Pi'nin kendi IP adresinden açılır.
- **Aynı ev ağında:** PC/telefondaki tarayıcı eklentisini (`http://<pi-ip>:8765` + `SDM_WEB_PASSWORD`) veya Android uygulamasını kullanarak kendi tarayıcınızdaki oturumu tek tıkla Pi'ye aktarın.
- **Yedek yol:** Giriş penceresi yetmezse **Raspberry Pi Connect** (resmi) veya **Tailscale + VNC** üzerinden Pi'deki görünür tarayıcıya bağlanıp (Pi'nin kendi ev IP'sinden) doğrulamayı elle tamamlayıp oturumu yenileyin.

İlgili: [[Durum Notu (durum.md)]] · [[Sorun Giderme]]
