---
tags: [durum, changelog]
updated: 2026-12-29
---

# Sürüm Geçmişi (Changelog)

← [[00 - Ana Sayfa (MOC)]]

> [!note] GitHub deposu 2026-12-29'da tek commit ile yeniden oluşturuldu
> `v1.0.0`–`v1.3.0` etiketleri, sürüm sayfaları, hazır paketleri ve aşağıdaki commit numaraları artık GitHub'da yok.

## Yayımlanmamış (`v1.3.0` sonrası)
- [[Telegram Botu ve Mini App]]: panel Telegram'ın içinde açılır, bot yalnızca izinli kişilerle özel sohbette çalışır, tünel yeniden başlatılıp adresi görülür, yayın izleme kapatılabilir.
- [[Panel İçinde Giriş Penceresi]]: hesaplar uzaktan, sitenin gerçek giriş sayfasıyla eklenir.
- [[Steam Profilinden Oyun Okuma]]: herkese açık profilden, girişsiz ve Chromium'suz.
- [[Hesap Başına Proxy ve VPN]]: her hesap kendi IP adresiyle bağlanabilir.
- [[Birden Çok Oyun]]: oyunlar sırayla ya da iki kanal birden izlenir; ikinci yayının sayılıp sayılmadığı ölçülür.
- [[Hata Denetimi]]: panelden, Telegram'dan ve komut satırından; kurulum dosyası da sonunda çalıştırır.
- [[Raspberry Pi Kurulum Dosyası]]: bellek sınırı ve seçenekler dosyanın başında.

## `v1.3.0` — 2026-12-28
- Yeni panel (Ana Sayfa, Keşfet, Oyunlar, Kanallar, Puanlar, Envanter, Ayarlar) ve ilk kurulum sihirbazı.
- Platform başına 10 hesap, birlikte ilerleyen ödüller, yalnızca listedeki oyunlar / bağlı ödüller, Steam'den oyun ekleme.
- Twitch: kodla giriş, canlı bildirimler (PubSub), kampanya taraması, kanal puanları, ödül kodları.
- Telegram botu (izinli kullanıcı listesiyle), cloudflared ile uzaktan erişim, platform başına veri kullanımı (sıfır video / en düşük kalite HLS).
- Kanala özel Twitch ödülleri: uzun yayıncı listelerinin tamamı taranır, bu ödüller öne alınabilir (`twitch_drop_scope`), yayıncısı çevrimdışı olan kampanya yeniden başlatmada unutulmaz, panel canlı kanalları gösterir.
- Otomatik ödül alma SOOP ve VK Video Live'a da eklendi; SOOP kodları *Kodlar* sekmesine düşer, VK'nın resmî kampanyaları ve ilerlemesi okunur.
- Genel denetim: bozuk ayar dosyası bütün ayarları sıfırlamıyor, sabitlenen kampanya yeniden başlatmada korunuyor, kuyruk kaldığı yerden sürüyor, sunucu hatası "oturum bitti" sanılmıyor, şifresiz panel başka sitelere kapalı, Steam oturumu kendiliğinden yenileniyor, SOCKS proxy ve giriş penceresinde proxy çalışıyor, telefon görünümü düzeltildi.

## `v1.2.0` — 2026-12-20
- Android uygulaması telefonda tek başına çalışır (9 platform).

## `v1.1.0` — 2026-12-17
- **Commits:** `9019e54`, `a3f6462`
- 4 yeni platform eklendi (**6 → 10**): VK Video Live, Bilibili Live, Douyu, Facebook Gaming.
- `TwitchDropsMiner`, `KickDropsMiner` ve `kickautodrops` özellikleri eklendi (kuyruk, kanal modalı, takip edilen kanallar, `cookies.txt` / `browser-cookie3`, `AvailableDrops`, kanal puanı, yüksek öncelikli geçiş, Kick drop kapsamı, proxy, Telegram, OS başlangıç, `lock.file`, durum renkli tepsi ikonu, açık/koyu tema, 8 dil).
- Abonelik / hediye abonelik ödülü hatırlatıcısı eklendi (Twitch, Kick, CHZZK).
- Aktif olmayan, yaklaşan ve hesap bağlantısı gereken tüm kampanyalar sayaçlı filtrelerle varsayılan görünür yapıldı.
- Çift dilli `README.md` (EN/TR), `docs/wiki/` (6 sayfa) ve `durum.md` eklendi.

## `v1.0.0` — 2026-12-16
- **Commits:** `45a5bea`, `77ce2cf`
- İlk 6 platform (Twitch, Kick, CHZZK, SOOP, Steam, YouTube), masaüstü uygulaması, headless `.env` / `systemd` / Docker, Chrome/Firefox eklentisi, Android uygulaması, 22 denetim hatası düzeltmesi ve `streamdropminer` yeniden adlandırması.
