# Platforms / Platformlar

[🇬🇧 English](#english) | [🇹🇷 Türkçe](#turkce)

---

<a id="english"></a>
## 🇬🇧 English

### Supported Platforms (10)

| Platform | Key | Tier | Auth Credentials | Watch Method | Sub-Reward Detection |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Twitch** | `twitch` | `full` | Sign-in with a code (`twitch.tv/activate`) / Android OAuth | HLS `.m3u8` + `.ts` `HEAD` (+ optional Spade GQL) | Yes (`fetchRewardCampaigns`) |
| **Kick** | `kick` | `full` | `session_token` (+ cookies) | Viewer WebSocket + HLS `HEAD` or `browser_lite` | Yes (non-watch rules) |
| **CHZZK** | `chzzk` | `full` | `NID_AUT`, `NID_SES` | HLS `HEAD` | Yes (non-`TIME_BASED`) |
| **SOOP** | `soop` | `drops_live` | Cookie header (`AuthTicket`/`PdboxTicket`) | Live API polling | No |
| **VK Video Live** | `vkvideo` | `drops_live` | Cookie header or Bearer token | HLS `HEAD` + watch signal (`api.live.vkvideo.ru`) | No |
| **Bilibili Live** | `bilibili` | `watchlist` | `SESSDATA` (+ `bili_jct`) | Room API + HLS `HEAD` | No |
| **Douyu** | `douyu` | `watchlist` | Cookie header (`acf_auth`/`acf_uid`) | Public `RoomApi` polling | No |
| **Steam Broadcast** | `steam` | `watchlist` | `steamLoginSecure`, `sessionid` (+ `steamRefresh_steam` to renew) | MPD `heartbeat` + HLS `HEAD` | No |
| **YouTube Gaming** | `youtube` | `watchlist` | Cookie header (`SID`/`SAPISID`) | `playback`/`watchtime` pings + HLS `HEAD` | No |
| **Facebook Gaming** | `facebook` | `watchlist` | `c_user`, `xs` | Desktop `PyQt6-WebEngine` (`browser_lite`) | No |

### Automatic Claiming
| Platform | How finished rewards are collected |
| :--- | :--- |
| Twitch, Kick, CHZZK | Claimed by the app |
| VK Video Live | Claimed by the app when the campaign reports that the watch time is reached. Repeatable campaigns are claimed every round |
| SOOP | Claimed by the app from the SOOP inventory. Codes go to *Inventory → Codes*. In-game items need the game account linked on SOOP first |
| Steam, YouTube | Delivered by the platform |
| Bilibili, Douyu | You claim them on the event page |
| Facebook Gaming | No Drops API |

SOOP and VK claiming was built from the sites' public scripts and tested with simulated servers, not yet with a real account. If a claim fails, the reward stays under *Ready to claim* and can be collected on the site.

### Important Platform Notes
- **Facebook Gaming:** Meta retired standalone Facebook Gaming Drops / Level Up APIs and returns `HTTP 400` to plain `httpx` requests. It therefore operates as a **watchlist** on desktop using `PyQt6-WebEngine` (muted, media segments blocked) and cannot run headless.
- **YouTube Gaming:** Google may block embedded WebView logins; use the Chrome/Firefox companion extension to transfer your session with one click.

### Excluded Platforms
- **Trovo** (`trovo.live`): DNS resolution fails (`getaddrinfo failed`).
- **DLive** (`dlive.tv`): Service discontinued.
- **OPENREC** (`openrec.tv`): Redirects to `mellow-fan.com`.
- **Rumble** (`rumble.com`): Protected by Cloudflare (`HTTP 403`).
- **TikTok LIVE**: Requires signed mobile APIs.
- **Discord Quests**: High account-ban risk from user-token self-bot automation.

---

<a id="turkce"></a>
## 🇹🇷 Türkçe

### Desteklenen Platformlar (10)

| Platform | Anahtar | Seviye | Oturum Bilgisi | İzleme Yöntemi | Abonelik Ödülü Tespiti |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Twitch** | `twitch` | `full` | Kodla giriş (`twitch.tv/activate`) / Android OAuth | HLS `.m3u8` + `.ts` `HEAD` (+ opsiyonel Spade GQL) | Evet (`fetchRewardCampaigns`) |
| **Kick** | `kick` | `full` | `session_token` (+ çerezler) | Viewer WebSocket + HLS `HEAD` veya `browser_lite` | Evet (izleme dışı kurallar) |
| **CHZZK** | `chzzk` | `full` | `NID_AUT`, `NID_SES` | HLS `HEAD` | Evet (`TIME_BASED` dışı) |
| **SOOP** | `soop` | `drops_live` | Cookie başlığı (`AuthTicket`/`PdboxTicket`) | Canlı API yoklaması | Hayır |
| **VK Video Live** | `vkvideo` | `drops_live` | Cookie başlığı veya Bearer token | HLS `HEAD` + izleme sinyali (`api.live.vkvideo.ru`) | Hayır |
| **Bilibili Live** | `bilibili` | `watchlist` | `SESSDATA` (+ `bili_jct`) | Oda API + HLS `HEAD` | Hayır |
| **Douyu** | `douyu` | `watchlist` | Cookie başlığı (`acf_auth`/`acf_uid`) | Açık `RoomApi` yoklaması | Hayır |
| **Steam Yayın** | `steam` | `watchlist` | `steamLoginSecure`, `sessionid` (+ yenileme için `steamRefresh_steam`) | MPD `heartbeat` + HLS `HEAD` | Hayır |
| **YouTube Gaming** | `youtube` | `watchlist` | Cookie başlığı (`SID`/`SAPISID`) | `playback`/`watchtime` ping + HLS `HEAD` | Hayır |
| **Facebook Gaming** | `facebook` | `watchlist` | `c_user`, `xs` | Masaüstü `PyQt6-WebEngine` (`browser_lite`) | Hayır |

### Otomatik Ödül Alma
| Platform | Biten ödül nasıl alınır |
| :--- | :--- |
| Twitch, Kick, CHZZK | Program alır |
| VK Video Live | Kampanya sürenin dolduğunu bildirince program alır. Tekrarlanan kampanyalarda her turda yeniden alır |
| SOOP | Program SOOP envanterinden alır. Kodlar *Envanter → Kodlar* sekmesine düşer. Oyun içi eşyalar için önce SOOP'ta oyun hesabı bağlanmalıdır |
| Steam, YouTube | Platform kendisi teslim eder |
| Bilibili, Douyu | Etkinlik sayfasından siz alırsınız |
| Facebook Gaming | Drops API'si yok |

SOOP ve VK'da alma, sitelerin herkese açık kodlarına bakılarak yazıldı ve sahte sunucularla sınandı; gerçek hesapla henüz denenmedi. Alma başarısız olursa ödül *Alınmaya hazır* bölümünde kalır ve siteden alınabilir.

### Önemli Platform Notları
- **Facebook Gaming:** Meta bağımsız Facebook Gaming Drops / Level Up API'lerini kapatmıştır ve düz `httpx` isteklerine `HTTP 400` döndürür. Bu nedenle masaüstünde `PyQt6-WebEngine` ile (sessiz, medya parçaları engelli) **takip listesi** olarak çalışır; ekransız modda çalışmaz.
- **YouTube Gaming:** Google gömülü WebView girişini engelleyebilir; oturumunuzu tek tıkla aktarmak için Chrome/Firefox eklentisini kullanın.

### Eklenmeyen Platformlar
- **Trovo** (`trovo.live`): DNS hatası veriyor (`getaddrinfo failed`).
- **DLive** (`dlive.tv`): Hizmeti durduruldu.
- **OPENREC** (`openrec.tv`): `mellow-fan.com` alan adına yönleniyor.
- **Rumble** (`rumble.com`): Cloudflare (`HTTP 403`) arkasında.
- **TikTok LIVE**: İmzalı mobil API gerektiriyor.
- **Discord Quests**: Kullanıcı token'ıyla otomasyonda yüksek hesap ban riski.
