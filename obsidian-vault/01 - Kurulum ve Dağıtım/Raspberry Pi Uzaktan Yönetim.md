---
tags: [kurulum, raspberry-pi]
updated: 2026-12-17
---

# Raspberry Pi Uzaktan Yönetim

← [[00 - Ana Sayfa (MOC)]] · [[Kurulum]]

## Önerilen Kurulum
1. `streamdropminer-v1.1.0-linux-headless-arm64.tar.gz` veya `deploy/install-linux.sh --headless --systemd` kullanın (~60–90 MB RAM).
2. `.env` içinde `SDM_HOST=0.0.0.0`, `SDM_PORT=8765`, `SDM_WEB_PASSWORD=...`, `SDM_HEADLESS=true`, `SDM_AUTO_START=true` ayarlayın.
3. Bildirim için `SDM_TELEGRAM_BOT_TOKEN` + `SDM_TELEGRAM_CHAT_ID` veya `SDM_DISCORD_WEBHOOK` ekleyin.
4. Ev dışından erişim için modemden port açmak yerine **Tailscale** veya **WireGuard** kullanın.

## Oturum Yenileme / Doğrulama Akışı
- **Aynı ev ağında:** PC/telefondaki tarayıcı eklentisini (`http://<pi-ip>:8765` + `SDM_WEB_PASSWORD`) veya Android uygulamasını kullanarak kendi tarayıcınızdaki oturumu tek tıkla Pi'ye aktarın.
- **Ev dışındayken (1–2 hafta):** Telegram/Discord uyarısı geldiğinde **Raspberry Pi Connect** (resmi) veya **Tailscale + VNC** üzerinden Pi'deki görünür tarayıcıya bağlanıp (Pi'nin kendi ev IP'sinden) doğrulamayı elle tamamlayıp oturumu yenileyin.

İlgili: [[Durum Notu (durum.md)]] · [[Sorun Giderme]]
