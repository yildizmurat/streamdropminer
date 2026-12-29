---
tags: [platform, ozet]
updated: 2026-12-28
---

# Platformlar Özeti

← [[00 - Ana Sayfa (MOC)]]

## Desteklenen 10 Platform
| Platform | Seviye | Yöntem | Otomatik Alım | Not |
| :--- | :--- | :--- | :--- | :--- |
| [[Twitch]] | `full` | HLS `HEAD` (+ Spade GQL) | Evet | Abonelik ödülü tespiti + kanal puanı |
| [[Kick]] | `full` | WS + HLS `HEAD` / `browser_lite` | Evet | Abonelik ödülü tespiti + kapsam filtresi |
| [[CHZZK ve SOOP\|CHZZK]] | `full` | HLS `HEAD` | Evet | `TIME_BASED` dışı ödül tespiti |
| [[CHZZK ve SOOP\|SOOP]] | `drops_live` | Canlı yoklama | Evet (envanterden) | `is_drops=1` tarama |
| [[VK Video Live, Bilibili ve Douyu\|VK Video Live]] | `drops_live` | HLS `HEAD` + izleme sinyali | Evet | Resmî kampanyalar + `drops`/`дропс` başlıkları + takip listesi |
| [[VK Video Live, Bilibili ve Douyu\|Bilibili Live]] | `watchlist` | HLS `HEAD` | Web'den | Oda takip listesi |
| [[VK Video Live, Bilibili ve Douyu\|Douyu]] | `watchlist` | Açık `RoomApi` | Web'den | Oda takip listesi |
| [[Steam, YouTube ve Facebook Gaming\|Steam Yayın]] | `watchlist` | MPD heartbeat + HLS `HEAD` | Otomatik | Trend + SteamID64 listesi |
| [[Steam, YouTube ve Facebook Gaming\|YouTube Gaming]] | `watchlist` | Watchtime ping + HLS `HEAD` | Otomatik | Espor kanal takip listesi |
| [[Steam, YouTube ve Facebook Gaming\|Facebook Gaming]] | `watchlist` | Masaüstü `PyQt6-WebEngine` | Yok | Meta Drops API kapalı, düz HTTP `400` |

## Eklenmeyen Platformlar
- **Trovo** (`trovo.live`): DNS hatası (`getaddrinfo failed`).
- **DLive** (`dlive.tv`): Hizmeti durduruldu.
- **OPENREC** (`openrec.tv`): `mellow-fan.com` adresine yönleniyor.
- **Rumble** (`rumble.com`): Cloudflare (`HTTP 403`).
- **TikTok LIVE**: İmzalı mobil API gerektiriyor.
- **Discord Quests**: Kullanıcı token'ıyla otomasyon ban riski.
