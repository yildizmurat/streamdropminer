# Proje Durum Notu / Project Status Note (`v1.3.0`)

**Tarih / Date:** 2026-12-28  
**Sürüm / Version:** `1.3.0`

---

## 1. Projeye Eklenmeyen Bileşenler (Not)

Aşağıdaki araç ve özellikler projeye **eklenmemiştir** (yerel/test amaçlı veya isteğe bağlı seçenek olarak da kodlanmamıştır):

- `undetected-chromedriver`
- `curl_cffi` ile TLS parmak izi taklidi (impersonation)
- CAPTCHA / Cloudflare / Turnstile doğrulamalarını otomatik atlatmaya veya çözmeye yönelik araçlar
- Chrome `.crx` eklenti yüklemesi (`PyQt6-WebEngine` tarafından yerel olarak desteklenmemektedir)
- Ulaşılamayan / kapalı veya eklenmeyen platformlar:
  - **Trovo** (`trovo.live`) — DNS çözümleme hatası (`getaddrinfo failed`)
  - **DLive** (`dlive.tv`) — hizmet durdurulmuş (*Service Discontinued*)
  - **OPENREC** (`openrec.tv`) — `mellow-fan.com` alan adına yönleniyor
  - **Rumble** (`rumble.com`) — Cloudflare doğrulama yanıtı (`HTTP 403`)
  - **TikTok LIVE** — imzalı mobil API gereksinimi
  - **Discord Quests** — kullanıcı oturumuyla otomasyon riski

## 2. Mevcut Durum (Projede Bulunanlar)

- **HTTP / Tarayıcı katmanı:** Standart `httpx` istemcisi, `websockets` ve masaüstü için normal `PyQt6-WebEngine` (Chromium) penceresi kullanılır.
- **Oturum ve doğrulama akışı:**
  - Masaüstünde gömülü normal tarayıcı penceresiyle giriş (`dropminer/desktop/login_window.py`) — 2FA veya doğrulama çıkarsa kullanıcı kendisi tamamlar.
  - Chrome/Edge/Brave/Firefox eşlikçi eklentisiyle (`extension/`) mevcut tarayıcı oturumunu tek tıkla sunucuya aktarma.
  - Netscape `cookies.txt` / JSON içe aktarma ve isteğe bağlı yerel `browser-cookie3` desteği (`dropminer/cookies_io.py`).
  - Android eşlikçi uygulaması (`android/`) üzerinden WebView girişi ve aktarım.
  - HTTP `403`/`429`/`503` doğrulama sayfalarında platforma istek gönderimi durur, madencilik duraklar ve tek seferlik bildirim gider. Kullanıcı doğrulayıp **Doğruladım, devam et** der veya program 30 dk → 6 saat aralıklarla kendisi yeniden dener.
  - HTTP `429` yanıtlarında `Retry-After` süresine uyulur (yoksa 30 sn → 15 dk artan bekleme). Ağ hataları madenciliği durdurmaz, artan beklemeyle yeniden denenir.
  - Bu duraklat/devam et akışı şimdilik Python uygulamasında vardır; Android'in yerel motorunda henüz yoktur.
- **Desteklenen 10 platform:** Twitch, Kick, CHZZK, SOOP, VK Video Live, Bilibili Live, Douyu, Steam Yayın, YouTube Gaming, Facebook Gaming.
- **Veri kullanımı:** Varsayılan sıfır videodur. Seçilen platformlarda yayın en düşük kalitede HLS ile indirilir (`dropminer/hls.py`, `PlatformProvider.play_video`); izleme sinyali her durumda sürer. YouTube, Douyu ve Facebook'ta HLS adresi olmadığından yalnızca sinyal vardır.
- **Twitch canlı bildirimleri:** Ödül ilerlemesi, yayın açılış/kapanışı, oyun değişikliği ve puanlar Twitch'in PubSub bağlantısından gelir (`dropminer/providers/twitch_realtime.py`). Motor kanal seçimini ve geçişleri bu olaylara göre yapar; bağlantı yoksa düzenli yoklamaya döner. Diğer platformlar yoklamayla çalışır. Android'in yerel motorunda bu özellik yoktur.
- **Web paneli:** Ana Sayfa, Keşfet, Oyunlar, Kanallar, Puanlar, Envanter ve Ayarlar. Sayfa düzeni GrubDrops'tan esinlenmiştir; AGPL-3.0 lisanslı olduğu için kodu, stil dosyası veya logosu kullanılmamıştır. TwitchDropsMiner (MIT) bildirimi `THIRD_PARTY_NOTICES.md` dosyasındadır.
- **Hesaba özel işler:** Adlı oyun listeleri, atlanan oyunlar, elle sıralama, uyku saati, günlük tarama, kanal puanları ve ödül kodları `dropminer/account_features.py` dosyasındadır.
- **Telegram botu:** `dropminer/telegram_bot.py` uzun yoklamayla dinler, port açmaz. Yalnızca panelde üretilen kodla bağlanan sahibinden ve `telegram_allowed_users` listesindeki kişilerden komut alır; başkalarına yanıt vermez, panelde izin bekleyen olarak gösterir.
- **Uzaktan erişim:** `dropminer/remote_access.py` cloudflared'ı yönetir. Tünel ana porta değil, 127.0.0.1:8766'daki ayrı kapıya bağlanır; oradan gelen her istek panel şifresi ister. Şifre veya OIDC yoksa tünel açılmaz.
- **Hata denetimi:** `dropminer/checkup.py` cihazı, bağlantıları, botu, tüneli, günlüğü ve hesapları dener. Panelden, Telegram'dan (`/denetim`, yalnızca sahibi) ve `main.py --check` ile çalışır; ayar değiştirmez.
- **Bozuk kayıtlar:** Ayar, kuyruk veya geçmiş dosyasında okunamayan bir değer varsa yalnızca o değer atlanır, eski dosya `.bozuk` adıyla saklanır ve günlüğe yazılır.
- **Şifresiz panelin korunması:** Başka sitelerden gelen istekler ve tanınmayan alan adları reddedilir (`foreign_host`, `foreign_origin`). Kendi alan adı için `SDM_PUBLIC_URL` gerekir.
- **Kanala özel Twitch ödülleri:** Yayıncı listesinin tamamı `users(ids)` sorgusuyla 100'erli taranır (`_listed_live`). Sıra `twitch_drop_scope` ile belirlenir, varsayılan kanala özel olanlar öndedir. Twitch bu kampanyaları yalnızca yayıncı canlıyken bildirdiği için bilinenler `data/campaign_memory.json` dosyasında saklanır. Gerçek veriyle denendi (28.12.2026): 855 kanallı listede ödülü veren 30 canlı kanal bulundu. Android'in yerel motorunda yoktur.
- **Otomatik ödül alma:** Twitch, Kick, CHZZK, SOOP ve VK Video Live. SOOP'ta envanterdeki alınmamış ödüller, VK'da süresi dolan kampanyalar alınır; SOOP kodları `reward_codes.json` dosyasına kaydedilir. Bilibili ve Douyu ödülleri sitelerinden elle alınır.
- **İlerleme bildirmeyen platformlar:** SOOP, Bilibili, Douyu, Steam, YouTube ve Facebook izleme süresini bildirmez. Program izlediği dakikayı kendisi sayar ve kampanyalar arasında sırayla geçer. VK Video'nun resmî kampanyaları hesap bağlıyken ilerlemeyi bildirir (`reports_progress`).
- **Diğer öne çıkanlar:** Abonelik/hediye abonelik ödülü hatırlatıcıları, pasif/yaklaşan/bağlantısız kampanyaların görünümü, hedef dakikalı izleme kuyruğu, takip edilen kanallar tablosu, HTTP/SOCKS proxy desteği, Discord/Telegram/ntfy/JSON webhook/masaüstü bildirimleri, günlük özet, uyku saati, panele OIDC ile giriş, tek-örnek kilidi (`data/lock.file`), açık/koyu tema ve 8 dil desteği.

## 3. Bilinen Kısıtlar ve İleride Kontrol Edilecekler

- **Facebook Gaming:** Meta bağımsız Facebook Gaming Drops / Level Up API'lerini kaldırmıştır ve düz `httpx` isteklerine `HTTP 400` döndürür. Bu nedenle yalnızca takip listesi olarak çalışır ve masaüstünde `PyQt6-WebEngine` gerektirir (ekransız / headless ortamda çalışmaz).
- **Ekransız (Raspberry Pi) cihazlarda doğrulama:** Bir platform IP/oturum için doğrulama veya yeniden giriş isterse bu adımın kullanıcının kendi tarayıcısında (veya Raspberry Pi Connect / VNC ile görünür pencerede) tamamlanıp oturumun eklenti/panel/Android üzerinden yenilenmesi gerekir.
- **Twitch girişi ve kampanya keşfi:** Twitch gömülü giriş penceresini reddediyor (Google/Apple girişi de orada takılıyor) ve web oturumuna kampanya vermiyor. Önerilen yol kodla giriştir (`twitch.tv/activate`, TV istemcisi). Bu oturumda `dropCampaigns` boş geldiği için kampanyalar drop'lu yayınlar taranarak bulunur (`_discover_campaigns`, 30 dakikada bir, yaklaşık 100-130 KB). Henüz yayını olmayan yaklaşan kampanyalar bu yolla görünmez.
- **Birden çok hesap:** Platform başına 10 hesaba kadar desteklenir (`twitch`, `twitch:2`, …). Her hesaba kendi proxy ya da VPN'i verilebilir. Tarayıcı parmak izini değiştirmek gibi hesapları gizleyen araçlar yoktur, eklenmeyecektir. Android'in yerel motorunda bu özellik yoktur.
- **Steam hesabından oyun okuma:** İstek biçimi belgelerden ve sahte yanıtlarla doğrulandı, gerçek Steam oturumuyla denenmedi. Kurulu oyunları okuma gerçek bilgisayarda denendi (28.12.2026).
- **Steam oturumu:** Yaklaşık 24 saat sürer. Yenileme çerezi alındıysa program bitmeden yeniler. Akış sahte yanıtlarla sınandı, gerçek hesapla denenmedi.
- **Program iletilerinin dili:** Panel 8 dildedir, ancak sunucunun ürettiği durum, günlük ve bildirim metinleri yalnızca Türkçedir.
- **Telegram botu:** Gerçek bir botla Raspberry Pi'de çalışıyor (29.12.2026); mini uygulama gerçek Telegram'da açıldı.
- **Uzaktan erişim:** Hızlı tünel, gerçek cloudflared ve sahte verili panelle internet üzerinden denendi (28.12.2026). Kendi alan adı (tünel belirteci) yalnızca sahte cloudflared ile denendi.
- **Ağın DNS yanıtını saklaması:** Raspberry Pi'de görüldü ve düzeltildi (29.12.2026): ağ, `1.1.1.1`'e giden UDP sorularını kendisi yanıtlıyor ve "yok" yanıtını saklıyordu. Tünel adresinin kaydı artık TCP ile sorulur.
- **Aynı anda birden çok ödül:** Twitch hesap başına tek yayını saydığı için yalnızca o yayında birlikte ilerleyen ödüller toplanır. 
- **Aynı anda birden çok oyun:** `multi_game` ile oyunlar sırayla ya da iki kanal birden izlenir. Gerçek Twitch hesabıyla ölçüldü (29.12.2026): 13 dakikada oyunlardan birine 12, öbürüne 2 dakika yazıldı, yani tek yayın sayılıyor. Program ikinci kanalı kendisi kapattı. Kick'te ve sırayla izleme gerçek hesapla henüz görülmedi.
- **Steam profilinden okuma:** Gerçek bir profille denendi (29.12.2026): anahtarsız, oyunların yalnızca bir bölümü bulundu. Gerçek Steam'in geçersiz anahtara verdiği ret doğru gösteriliyor; geçerli anahtarla okuma yalnızca sahte yanıtlarla denendi.
- **Hesap başına proxy ve VPN:** Gerçek `wireproxy`, WireGuard sunucusu, `tinyproxy` ve `microsocks` ile Pi'de denendi (29.12.2026): yalnızca seçilen hesap tünelden geçti, sunucu kapanınca asıl IP'ye dönülmedi, giriş penceresi üçüyle de açıldı. Ücretli bir VPN hizmetiyle denenmedi.
- **Raspberry Pi kurulum dosyası:** Gerçek bir Pi'de (Debian 13, arm64) güncelleme olarak çalıştırıldı; sıfırdan kurulum geçici bir dosya katmanında denendi. Chromium, `cloudflared` ve `wireproxy` indirmeleri de orada denendi (29.12.2026).
- **Kick puanları, takip edilen kanallar ve günlük ödül:** Uç noktalar girişsiz isteklerle bulundu, yanıt alanları gerçek hesapla görülmedi. Kick hesabı bağlanınca denenmelidir. Günlük ödül kapalı gelir; Kick bunu otomatikleştiren hesapları yasaklayabilir.
- **Bağlı olmayan oyun hesabı:** Twitch bu ödüllerin talebine "tamam" yanıtı verip teslim etmeyebiliyor. Program envanterden kontrol eder, ödülü 6 saatte bir yeniden dener ve tek bildirim gönderir.
- **SOOP ve VK'da ödül alma:** Uç noktalar sitelerin herkese açık kodlarından çıkarıldı. VK kampanya listesi gerçek veriyle okundu (28.12.2026); VK izleme sinyali, her iki platformda ödül alma ve SOOP envanteri yalnızca sahte sunucularla denendi. Android'in yerel motorunda yoktur.
- **Canlı hesap doğrulaması:** Twitch'te kodla giriş, drop ilerlemesi, ödül alma, ödül kodu toplama ve izleme puanı gerçek hesapla görüldü (27.12.2026). Twitch baskınları, izleme serisi, ikinci kanal, uyku saati, OIDC, ntfy ve JSON webhook gerçek ortamda henüz denenmedi. `fetchRewardCampaigns`, `AvailableDrops`, `ClaimCommunityPoints`, Telegram gönderimi, Kick mini oynatıcı, `browser-cookie3` ve yeni eklenen 4 platformun girişli (çerezli) akışları birim/mock testleriyle doğrulanmıştır; gerçek hesapla kullanımda canlı test edilmelidir.
