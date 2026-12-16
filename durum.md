# Proje Durum Notu / Project Status Note (`v1.1.0`)

**Tarih / Date:** 2026-12-17  
**Sürüm / Version:** `1.1.0`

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
  - HTTP `403`/`429`/`503` doğrulama sayfalarında `ChallengeRequiredError` fırlatılarak kullanıcıya uyarı gösterilir.
- **Desteklenen 10 platform:** Twitch, Kick, CHZZK, SOOP, VK Video Live, Bilibili Live, Douyu, Steam Yayın, YouTube Gaming, Facebook Gaming.
- **Diğer öne çıkanlar:** Abonelik/hediye abonelik ödülü hatırlatıcıları, pasif/yaklaşan/bağlantısız kampanyaların görünümü, hedef dakikalı izleme kuyruğu, takip edilen kanallar tablosu, HTTP/SOCKS proxy desteği, Discord/Telegram/masaüstü bildirimleri, tek-örnek kilidi (`data/lock.file`), açık/koyu tema ve 8 dil desteği.

## 3. Bilinen Kısıtlar ve İleride Kontrol Edilecekler

- **Facebook Gaming:** Meta bağımsız Facebook Gaming Drops / Level Up API'lerini kaldırmıştır ve düz `httpx` isteklerine `HTTP 400` döndürür. Bu nedenle yalnızca takip listesi olarak çalışır ve masaüstünde `PyQt6-WebEngine` gerektirir (ekransız / headless ortamda çalışmaz).
- **Ekransız (Raspberry Pi) cihazlarda doğrulama:** Bir platform IP/oturum için doğrulama veya yeniden giriş isterse bu adımın kullanıcının kendi tarayıcısında (veya Raspberry Pi Connect / VNC ile görünür pencerede) tamamlanıp oturumun eklenti/panel/Android üzerinden yenilenmesi gerekir.
- **Canlı hesap doğrulaması:** Twitch `fetchRewardCampaigns`, `AvailableDrops`, `ClaimCommunityPoints`, Telegram gönderimi, Kick mini oynatıcı, `browser-cookie3` ve yeni eklenen 4 platformun girişli (çerezli) akışları birim/mock testleriyle doğrulanmıştır; gerçek hesapla kullanımda canlı test edilmelidir.
