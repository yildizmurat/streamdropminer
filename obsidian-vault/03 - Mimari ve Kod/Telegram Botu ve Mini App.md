---
tags: [ozellik, telegram, guvenlik]
updated: 2026-12-29
---

# Telegram Botu ve Mini App

← [[00 - Ana Sayfa (MOC)]] · [[Proje Mimarisi]]

## Kim kullanabilir
- Yalnızca `SDM_TELEGRAM_CHAT_ID` (bot sahibi) ve sahibin izin verdiği kişiler (`SDM_TELEGRAM_ALLOWED_USERS` ya da **Ayarlar → Bildirimler**).
- Bot yalnızca özel sohbette çalışır; gruplarda ve kanallarda komut kabul etmez.

## Mini App
Uzaktan erişim açıkken bot sohbetindeki menü düğmesi paneli Telegram'ın içinde açar. Düğme yalnızca bot sahibine tanımlanır. Panel, Telegram'ın imzaladığı kimlik bilgisini bot anahtarıyla doğrular; süresi geçmiş ya da başka kişiye ait bilgi reddedilir (`POST /api/panel-auth/telegram`).

Tam ekran istenmez. Bilgisayardaki Telegram'da küçük bir pencere açılır; kenarından çekilip genişletilince panel bilgisayar düzenine geçer.

## Uzaktan yönetim
- **Tüneli yeniden başlat:** Geçici Cloudflare adresi değişir; yeni adres panelde ve botta gösterilir. Yalnızca bu programın kendi tüneli yeniden başlar, cihazdaki diğer `cloudflared` süreçleri etkilenmez.
- **Yayın izlemeyi kapat:** `/izleme` ya da paneldeki anahtar bütün izlemeyi durdurur, bot ve panel çalışmayı sürdürür (`watching_enabled`, `SDM_WATCHING`).
- **Hata denetimi:** `/denetim` ya da yardım ekranındaki düğme; yalnızca bot sahibi. Ayrıntı: [[Hata Denetimi]].

## Kod
`dropminer/telegram_bot.py`, `dropminer/web/auth.py`, `dropminer/remote_access.py`

İlgili: [[Panel İçinde Giriş Penceresi]] · [[Raspberry Pi Uzaktan Yönetim]]
