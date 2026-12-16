---
tags: [mimari, api]
updated: 2026-12-17
---

# API Uç Noktaları

← [[00 - Ana Sayfa (MOC)]] · [[Proje Mimarisi]]

Panel şifresi (`SDM_WEB_PASSWORD`) ayarlıysa `/api/health` ve `/api/panel-auth/*` dışındaki tüm uç noktalar oturum çerezi veya `X-API-Key` başlığı ister.

| Yöntem | Yol | Açıklama |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Sunucu durumu, sürüm, şifre gereksinimi |
| `GET/POST` | `/api/panel-auth/{status,login,logout}` | Panel kimlik doğrulama |
| `GET` | `/api/state` | Anlık durum, kota, kuyruk, abonelik ödülleri |
| `GET` | `/api/campaigns?platform=` | Tüm kampanyalar (sıralı) |
| `GET` | `/api/channels?platform=` | Takip edilen canlı kanallar |
| `GET` | `/api/sub-rewards?include_dismissed=` | Abonelik/hediye abonelik ödülleri |
| `POST` | `/api/sub-rewards/{id}/dismiss` | Hatırlatmayı gizle |
| `POST` | `/api/sub-rewards/reset` | Gizlenenleri sıfırla |
| `GET/POST` | `/api/queue` | Kuyruğu listele / öğe ekle |
| `POST` | `/api/queue/add-campaign` | Kampanyadan tek veya tüm kanalları ekle |
| `POST` | `/api/queue/{start,stop}` | Kuyruğu başlat / durdur |
| `PATCH/DELETE` | `/api/queue/{id}` | Öğeyi güncelle / sil |
| `POST` | `/api/queue/{id}/{action,move}` | `start`/`pause`/`resume`/`stop`/`reset` veya taşı |
| `PUT` | `/api/config` | Kısmi ayar güncelleme |
| `POST` | `/api/miner/{start,stop}` | Tümünü başlat / durdur |
| `POST` | `/api/miner/{platform}/{start,stop,refresh,watch,auto}` | Platform kontrolü |
| `POST` | `/api/auth/{platform}/{token,browser,validate,logout}` | Giriş / doğrulama / çıkış |
| `POST` | `/api/auth/{platform}/{import-cookies-txt,import-browser}` | `cookies.txt` veya `browser_cookie3` içe aktarma |
| `POST` | `/api/rewards/claim` | Hazır ödülü talep et |
| `POST` | `/api/notifications/test` | Masaüstü / Discord / Telegram test bildirimi |
| `POST` | `/api/stats/reset` | Kota istatistiklerini sıfırla |
| `GET/POST` | `/api/logs`, `/api/logs/clear` | Günlükleri oku / temizle |
| `GET` | `/api/debug/dump` | Gizli alanları maskelenmiş hata ayıklama JSON |
| `WS` | `/ws/events` | Canlı durum ve günlük akışı |
