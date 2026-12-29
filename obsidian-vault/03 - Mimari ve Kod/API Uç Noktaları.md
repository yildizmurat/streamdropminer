---
tags: [mimari, api]
updated: 2026-12-29
---

# API Uç Noktaları

← [[00 - Ana Sayfa (MOC)]] · [[Proje Mimarisi]]

Panel şifresi (`SDM_WEB_PASSWORD`) ayarlıysa veya istek Cloudflare Tunnel'dan geliyorsa `/api/health` ve `/api/panel-auth/*` (şifre değiştirme hariç) dışındaki tüm uç noktalar oturum çerezi veya `X-API-Key` başlığı ister.

| Yöntem | Yol | Açıklama |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Sunucu durumu, sürüm, şifre gereksinimi |
| `GET/POST` | `/api/panel-auth/{status,login,logout}` | Panel kimlik doğrulama |
| `GET` | `/api/state` | Anlık durum, kota, kuyruk, abonelik ödülleri, sıradakiler (`up_next`), canlı ilerleme (`progress`), bugünkü sayılar (`today`) |
| `GET` | `/api/history` | Alınan ödüllerin geçmişi |
| `GET` | `/api/campaigns?platform=` | Tüm kampanyalar (sıralı). Yayıncı listesi yerine `channel_count` ve `live_channels` döner |
| `GET` | `/api/campaigns/{id}/channels?platform=` | Kampanyanın kanalları; ödülü şu an verenler önde (`gives_drops`) |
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
| `POST` | `/api/miner/{platform}/{start,stop,resume,refresh,watch,auto}` | Platform kontrolü |
| `POST` | `/api/auth/{platform}/{token,browser,validate,logout}` | Giriş / doğrulama / çıkış |
| `POST` | `/api/auth/{platform}/device`, `/api/auth/{platform}/device/cancel` | Kodla giriş (Twitch): kodu alır / beklemeyi iptal eder; onay arka planda beklenir |
| `POST` | `/api/auth/{platform}/{import-cookies-txt,import-browser}` | `cookies.txt` veya `browser_cookie3` içe aktarma |
| `POST` | `/api/rewards/claim` | Hazır ödülü talep et |
| `POST` / `DELETE` | `/api/accounts`, `/api/accounts/{hesap}` | Aynı platforma hesap ekle (`{platform}`) / ek hesabı kaldır |
| `PUT` | `/api/accounts/{hesap}/settings` | Hesap tercihleri: `mode`, `game_list`, `skipped_games`, `points_channels` |
| `GET` | `/api/steam/library` | Son okunan Steam oyunları; platformdaki adı, aktif kampanya sayısı ve bağlantı durumuyla |
| `POST` | `/api/steam/library/refresh` | Kitaplığı yeniden oku: `{source: profile\|account\|local}` |
| `PUT` | `/api/accounts/{hesap}/connection` | Hesabın internete çıkışı: `{connection: ""\|direct\|proxy\|vpn, proxy_url, wireguard}` |
| `POST` | `/api/accounts/{hesap}/ip` | Hesabın dışarıdan görünen IP adresi ve ülkesi |
| `POST` | `/api/accounts/{hesap}/up-next` | Sırayı düzenle: `{action: move\|next\|reset, campaign_id, direction}` |
| `GET/POST` | `/api/points`, `/api/points/refresh` | Kanal puanı bakiyeleri / platformdan yeniden oku |
| `GET` | `/api/codes` | Twitch bildirimlerinden toplanan ödül kodları |
| `GET` | `/api/panel-auth/oidc/{login,callback}` | OIDC ile panel girişi |
| `POST` | `/api/panel-auth/telegram` | Telegram Mini App'in imzalı kimliğiyle panel girişi |
| `POST` | `/api/telegram/pair` | Telegram sohbetini bağlamak için 10 dakikalık tek kullanımlık kod ve bağlantı üretir |
| `POST` | `/api/telegram/requests/{user_id}/dismiss` | Bota yazan izinsiz kişiyi bekleyenlerden kaldırır (izin vermek için `PUT /api/config` → `telegram_allowed_users`) |
| `POST` | `/api/panel-auth/password` | Panel şifresini belirler; şifreyle açılmış oturumda `current` (şu anki şifre) da gerekir |
| `POST` | `/api/remote/restart` | Cloudflare tünelini yeniden başlatır |
| `POST` | `/api/notifications/test` | Masaüstü / Discord / Telegram / ntfy / webhook test bildirimi |
| `POST` | `/api/stats/reset` | Kota istatistiklerini sıfırla |
| `GET/POST` | `/api/logs`, `/api/logs/clear` | Günlükleri oku / temizle |
| `GET` | `/api/debug/dump` | Gizli alanları maskelenmiş hata ayıklama JSON |
| `POST` | `/api/check` | [[Hata Denetimi]]: bulgular, en önemlisi üstte |
| `WS` | `/ws/events` | Canlı durum ve günlük akışı |
| `WS` | `/ws/login/{platform}` | [[Panel İçinde Giriş Penceresi]]: görüntü, fare ve tuşlar |

`{platform}` yerine ek hesaplarda hesap anahtarı yazılır: `twitch:2`, `kick:2`…
