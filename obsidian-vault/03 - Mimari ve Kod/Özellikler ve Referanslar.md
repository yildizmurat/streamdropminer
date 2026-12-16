---
tags: [mimari, ozellik]
updated: 2026-12-17
---

# Özellikler ve Referanslar

← [[00 - Ana Sayfa (MOC)]] · [[Proje Mimarisi]]

Tüm özellikler aşağıdaki projelerden esinlenilerek özgün kodla yazılmıştır:

## Abonelik / Hediye Abonelik Ödülü Hatırlatıcısı
- [[Twitch]] (`fetchRewardCampaigns`), [[Kick]] (`rule.id != 1` / abonelik kuralları) ve [[CHZZK ve SOOP|CHZZK]] (`TIME_BASED` dışı).
- Öncelikli, izlenen, aktif drop kampanyası olan ve geçmişte ödül alınan oyunlarla eşleştirir.
- `data/sub_rewards_state.json` ile tekilleştirir; panel banner'ı, **Abonelik** sekmesi, kampanya rozeti, masaüstü tepsi, Discord, Telegram ve eklenti rozetiyle uyarır.

## Aktif Olmayan Kampanyalar
- Varsayılan filtre **Hepsi** (`all`); `Aktif`, `Bağlantı Gerekli`, `Yaklaşan`, `Pasif / Diğer`, `Tamamlanan`, `Süresi Dolan` sekmeleri canlı sayaç gösterir.
- Bağlantısız kampanyalarda `🔗 Bağlantı Gerekli` rozeti ve `Bağla ↗` düğmesi görünür.

## TwitchDropsMiner (MIT)
- HLS `HEAD` sıfır video, 3 öncelik modu, `AvailableDrops` doğrulaması, bonus kanal puanı otomatik toplama, yüksek öncelikli geçiş + çevrimiçi bekleme, yaklaşan kampanya zamanlayıcı, takip edilen kanallar tablosu, yayıncı dili filtresi, proxy, işletim sistemi başlangıcı, tek-örnek kilidi, durum renkli tepsi ikonu, hata ayıklama JSON çıktısı, aynı hesap uyarısı.

## KickDropsMiner
- Hedef dakikalı izleme kuyruğu (`TEKRAR` offline atlama, yalnızca canlıyken süre işleme), avatarlı kampanya kanal modalı (tekli/tümünü ekle), isteğe bağlı `browser-cookie3`, Kick Tarayıcı Lite (zorunlu sessiz, `<video>` gizleme, mini oynatıcı, kalıcı profil), açık/koyu tema, 8 dil (`TR/EN/FR/DE/ES/RU/PL/PT`).

## kickautodrops (MIT)
- Netscape `cookies.txt` / JSON içe aktarma, Kick drop kapsamı (`all`, `streamers_first`, `streamers_only`, `general_only`), yayıncı oyun değiştirince otomatik kanal değiştirme, Telegram Bot bildirimleri.
