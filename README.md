<p align="center">
  <img src="assets/icon.png" alt="streamdropminer" width="84" />
</p>

<h1 align="center">streamdropminer</h1>

<p align="center">
  <strong>Low-bandwidth, multi-platform stream drop miner (10 platforms) — no video downloading.</strong><br/>
  <strong>Video indirmeden çalışan, ultra düşük kotalı çoklu platform drop madencisi (10 platform).</strong>
</p>

<p align="center">
  <a href="#english">🇬🇧 English</a> •
  <a href="#turkce">🇹🇷 Türkçe</a> •
  <a href="https://github.com/yildizmurat/streamdropminer/releases">Releases / Sürümler</a> •
  <a href="https://github.com/yildizmurat/streamdropminer/wiki">Wiki</a> •
  <a href="docs/wiki/Home.md">Docs</a> •
  <a href="durum.md">durum.md</a>
</p>

---

<a id="english"></a>
## 🇬🇧 English

**streamdropminer** monitors and farms game stream drops in the background across **10 platforms** with minimal bandwidth usage (typically a few KB/min instead of ~45 MB/min for 1080p60 video).

It ships with a **Windows & Linux desktop app** (`PyQt6-WebEngine` + system tray), a **standalone Android app** (native Kotlin + OkHttp/WebSocket + Android Foreground Service — runs directly on your phone with **no PC/Raspberry Pi/Termux needed**, plus optional Remote Server mode), a **headless server mode** for Raspberry Pi / Linux VPS (`.env` + `systemd` + Docker), a **Chrome/Edge/Brave/Firefox companion extension**, and a real-time web control panel.

Originally written with inspiration from [TwitchDropsMiner](https://github.com/DevilXD/TwitchDropsMiner) (MIT), [kickautodrops](https://github.com/PBA4EVSKY/kickautodrops) (MIT), [KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner), [StreamDropCollector](https://github.com/tsgsOFFICIAL/StreamDropCollector) (MIT), and [chzzk-drop-keeper](https://github.com/cm745633/chzzk-drop-keeper) (MIT).

### Supported Platforms (10)

| Platform | Tier | Low-Bandwidth Method | Auto-Claim |
| :--- | :--- | :--- | :--- |
| **Twitch** | Full | Lowest-quality HLS `.m3u8` + `.ts` **HTTP `HEAD`** (+ optional Spade GQL) | Yes |
| **Kick** | Full | Viewer WebSocket + HLS `HEAD` (fallback: muted `PyQt6-WebEngine` Browser Lite) | Yes |
| **CHZZK (Naver)** | Full | Public campaign discovery + HLS `HEAD` | Yes |
| **SOOP** *(ex-AfreecaTV)* | Live `[Drops]` | `is_drops=1` live discovery + lightweight polling | Yes, from SOOP Inventory *(new)* |
| **VK Video Live** *(ex-VK Play Live)* | Live `[Drops]` | Official drop campaigns + HLS `HEAD` + watch signal | Yes *(new)* |
| **Bilibili Live** | Watchlist | Room API + lowest-quality HLS `HEAD` | Via Bilibili event page |
| **Douyu** | Watchlist | Public `RoomApi` live polling | Via Douyu event page |
| **Steam Broadcast** | Watchlist + Trending | `getbroadcastmpd` + `heartbeat` + HLS `HEAD` | Automatic (inventory) |
| **YouTube Gaming** | Watchlist | `api/stats/playback` + `watchtime` + HLS `HEAD` | Automatic (linked account) |
| **Facebook Gaming** *(fb.gg)* | Watchlist | Desktop muted `PyQt6-WebEngine` (media segments blocked) | None *(Meta retired Drops API)* |

> **Note on excluded platforms & tools:** Trovo (DNS unreachable), DLive (discontinued), OPENREC (redirects to `mellow-fan.com`), Rumble (Cloudflare `HTTP 403`), TikTok LIVE (signed mobile API), and Discord Quests (self-bot risk) are not included. Anti-bot/CAPTCHA bypass tools (`undetected-chromedriver`, `curl_cffi` TLS impersonation, Cloudflare solvers) and Chrome `.crx` loading are intentionally **not** included — see [durum.md](durum.md).

### Key Features (`v1.3.0`)

- **Standalone Android App (No PC / Pi / Termux required):** Native Kotlin + OkHttp + WebSocket engine runs **9 platforms** directly inside an Android Foreground Service (`FOREGROUND_SERVICE_DATA_SYNC`) with ~99.9% bandwidth savings, live notification controls, embedded WebView + `cookies.txt`/token paste login, custom watch queue, all-campaign filters (including unlinked & upcoming), subscription reward reminders, and optional Remote Server mode in Settings.

- **Redesigned Web Panel:** *Home* (what is being mined now, progress, what comes next), *Discover* (every campaign, search and filters), *Games* (drag-and-drop priority list, selection mode, hidden games), *Channels* (live tracked channels and the watch queue), *Inventory* (in progress, ready to claim, claim history, subscription rewards) and *Settings* (saved as soon as you change them). Works on phones too.
- **Event-Driven Twitch Mining:** Over one live connection the miner receives drop progress, streams going online/offline, game changes and bonus points. It claims a finished drop at once, moves on when a channel goes offline, returns to a higher-priority game when it goes live, and leaves a channel whose progress stalls. If the connection is lost it falls back to regular polling. Can be turned off with *Twitch live updates* in Settings.
- **Several Accounts per Platform:** Add more accounts of the same platform under *Settings → Accounts*. All of them mine in parallel and appear on Home. Each account has its own game list, skipped games, queue order and mining mode. Whether several accounts are allowed depends on the platform's rules.
- **Named Lists & Up Next:** Keep several game lists and choose which account uses which. Reorder each account's queue, or use *Mine next*. Drops that cannot finish before their campaign ends are skipped, and a daily sweep claims anything left over.
- **Several Games at Once:** Let games take turns on one account, or try two channels together (experimental). The app measures whether the platform really counts both streams and goes back to taking turns if it does not.
- **Problem Check:** *Settings → System → Problem check*, `/check` in Telegram or `python main.py --check` looks at accounts, connections, the bot, the tunnel, memory and the log, and says what is wrong and how to fix it. It changes no setting.
- **Automatic Claiming:** Finished rewards are claimed on Twitch, Kick, CHZZK, SOOP and VK Video Live. SOOP reward codes are saved under *Inventory → Codes*. SOOP and VK claiming is new and has not been tried with a real account yet; the Android engine does not have it.
- **Channel-Only Drops (Twitch):** Some rewards only progress on certain channels. The app checks the whole channel list (even 800+ channels), watches one that is live and gives the drop, and waits for the streamer when none is. *Discover* shows how many are live and has a *Channel-only drops* filter.
- **Channel Points:** Per account: *drops only*, *drops + points* or *points only*. Bonus chests, watch streaks, raids and an optional second channel (Twitch); balances for Twitch and Kick on the *Points* page. Reward codes sent as Twitch notifications are collected under *Inventory → Codes*.
- **Sleep Window, Alerts & Sign-in:** Pause everything at night in your timezone. Desktop, Discord, Telegram, ntfy and JSON webhook alerts, plus a daily summary. Optional OIDC single sign-on for the panel and a first-run setup.
- **Telegram Bot & Mini App:** Check the status and control the app from Telegram: see progress, pick the next campaign, start or stop, scan, and edit your game list. The full panel also opens inside Telegram, for the bot's owner only. Only you (connected with a one-time code) and the people you allow in the panel can use it; everyone else is ignored. No open port is needed.
- **Remote Access:** Open the panel from your phone through Cloudflare Tunnel, without forwarding a port. It needs a panel password and the free [cloudflared](https://developers.cloudflare.com/tunnel/downloads/) program. Use a temporary address or your own domain.
- **Data Usage per Platform:** *Zero video* (default) only sends watch signals. *Lowest quality* really downloads the stream over HLS at its smallest size and discards it: about 50–300 MB per hour on most platforms. Set one general choice and override it per platform (Twitch, Kick, CHZZK, SOOP, VK Video, Bilibili, Steam).
- **Kick Daily Reward (experimental, off by default):** Kick may ban accounts that automate this. Use at your own risk.
- **Subscription / Gift-Sub Reward Reminders:** Detects Twitch *Support a Streamer* (`fetchRewardCampaigns`), Kick non-watch subscription/gift rules, and CHZZK non-`TIME_BASED` rewards. Instead of wasting watch time, it alerts you when matching campaigns exist for your priority, watched, active-drop, or recently claimed games (bell menu, **Inventory → Sub rewards**, campaign badge, tray notification, Discord webhook, Telegram bot, and extension badge).
- **All Campaigns Visible (including Inactive):** Shows active, **unlinked / account-link-required**, **upcoming**, **finished**, and **expired** campaigns with live pill counts, clear badges, and direct account-linking buttons.
- **Watch Only What You Want:** Two switches on the Games page: *Watch only games on my list* and *Watch only rewards with a linked account*.
- **Several Drops at Once:** Picks the stream that progresses the most drops in a game and lists them all on the Home page. Twitch counts one stream per account, so watching different games at the same time takes extra accounts or platforms.
- **Add Games from Steam:** Reads the games on your public Steam profile (no sign-in; with a [free Web API key](docs/wiki/Steam-API-Key.md) the whole list), in your connected Steam account or installed on this computer, matches them with campaigns, and adds the ones you pick to your list.
- **Smart Scheduling & Switching:** `ending_soonest` and `lowest_availability` order; game priority & exclusion lists; higher-priority preemption with configurable online delay; upcoming campaign wake-up scheduler; Kick drop scope (`all`, `streamers_first`, `streamers_only`, `general_only`); automatic switch when a Kick streamer changes games; optional Twitch `AvailableDrops` validation; Twitch bonus Channel Points auto-claim; broadcaster language filter; tracked live channels table.
- **Custom Watch Queue:** Add any channel/URL with a target minute limit (`0` = unlimited). Elapsed time ticks only while live; offline channels are flagged `RETRY` and revisited later; supports pause/resume/stop/reset/reorder and **Add single / Add all channels** straight from campaign modals (with avatars).
- **Flexible Login & Cookie Import:** Twitch sign-in with a code approved in your own browser (works headless), normal embedded Chromium login window, the site's own sign-in page shown inside the panel (headless devices, phones), one-click companion browser extension, Netscape `cookies.txt` / JSON import (paste or file upload), optional local `browser-cookie3` import, or `.env` variables for headless devices.
- **Desktop, Headless & UI Polish:** Dark/Light theme, 8 UI languages (`TR`, `EN`, `FR`, `DE`, `ES`, `RU`, `PL`, `PT`), HTTP/SOCKS proxy support, a separate proxy or WireGuard VPN per account, Windows/Linux OS autostart, `--tray` / `--log` / `--version` / `--allow-multiple` CLI flags, single-instance lock (`data/lock.file`), state-colored tray icon, Kick Browser Lite controls (enforce mute, hide `<video>`, always-on-top mini player, persistent profile), and redacted JSON debug dump (`/api/debug/dump`).

### Quick Start

- **Pre-built binaries:** Download from [GitHub Releases](https://github.com/yildizmurat/streamdropminer/releases) (Windows x64 `.zip`, Linux Desktop x64, Linux Headless x64/arm64, Android APK, Chrome `.zip`, Firefox `.xpi`).
  - On Windows, extract the ZIP and run `streamdropminer.exe` (keep it inside the folder alongside `_internal/`).
- **From source (Desktop):**
  ```bash
  pip install -r requirements-desktop.txt
  python main.py --desktop
  ```
- **From source (Raspberry Pi / Headless):**
  ```bash
  pip install -r requirements-core.txt
  cp .env.example .env   # set SDM_HOST=0.0.0.0, SDM_PORT=8765, SDM_WEB_PASSWORD=...
  python main.py --headless
  ```
  On a Raspberry Pi run `sudo ./deploy/install-raspberrypi.sh`; memory limit and options are at the top of the file. Or install as a `systemd` service (`./deploy/install-linux.sh --headless --systemd`) or run with Docker (`docker compose up -d --build`).
- **Build Windows/Linux executable locally:**
  ```bash
  python build/build_desktop.py             # Desktop (includes PyQt6-WebEngine)
  python build/build_desktop.py --headless  # Lightweight headless binary
  ```
- **Build browser extensions:** `python extension/build_extension.py`

### Documentation & Security

- Full bilingual wiki: [docs/wiki/Home.md](docs/wiki/Home.md) — [Installation](docs/wiki/Installation.md) · [Platforms](docs/wiki/Platforms.md) · [Features & Config](docs/wiki/Features-and-Configuration.md) · [Troubleshooting](docs/wiki/Troubleshooting.md).
- Credentials are stored locally in `data/sessions.dat` (encrypted with **Windows DPAPI** on Windows, `0600` permissions on POSIX) and never sent to third-party servers.
- Third-party licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Unofficial web/GQL endpoints are used; use solely with your own personal account at your own responsibility.

---

<a id="turkce"></a>
## 🇹🇷 Türkçe

**streamdropminer**, **10 yayın platformundaki** oyun ödüllerini (Drops) **video indirmeden**, arka planda ve **ultra düşük internet kotasıyla** takip edip toplayan çoklu platform madencisidir (1080p60 ~45 MB/dk yerine genellikle birkaç KB/dk).

**Windows ve Linux masaüstü uygulaması** (`PyQt6-WebEngine` + sistem tepsisi), **telefonda tek başına çalışan bağımsız Android uygulaması** (yerel Kotlin + OkHttp/WebSocket + Android Foreground Service — **PC, Raspberry Pi veya Termux olmadan** doğrudan telefonda çalışır, isteğe bağlı uzak sunucu modu da bulunur), Raspberry Pi / ekransız sunucu modu (`.env` + `systemd` + Docker), **Chrome/Edge/Brave/Firefox eklentisi** ve canlı web kontrol paneli içerir.

Mimari olarak [TwitchDropsMiner](https://github.com/DevilXD/TwitchDropsMiner) (MIT), [kickautodrops](https://github.com/PBA4EVSKY/kickautodrops) (MIT), [KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner), [StreamDropCollector](https://github.com/tsgsOFFICIAL/StreamDropCollector) (MIT) ve [chzzk-drop-keeper](https://github.com/cm745633/chzzk-drop-keeper) (MIT) projelerinden esinlenilerek özgün olarak yazılmıştır.

### Desteklenen Platformlar (10)

| Platform | Destek Seviyesi | Düşük Kota Yöntemi | Otomatik Ödül Alma |
| :--- | :--- | :--- | :--- |
| **Twitch** | Tam Destek | En düşük kalite HLS `.m3u8` + `.ts` **HTTP `HEAD`** (+ opsiyonel Spade GQL) | Evet |
| **Kick** | Tam Destek | Viewer WebSocket + HLS `HEAD` (yedek: sessiz `PyQt6-WebEngine` Tarayıcı Lite) | Evet |
| **CHZZK (Naver)** | Tam Destek | Halka açık kampanya keşfi + HLS `HEAD` | Evet |
| **SOOP** *(eski AfreecaTV)* | Canlı `[Drops]` | `is_drops=1` canlı yayın keşfi + düşük boyutlu yoklama | Evet, SOOP Envanteri'nden *(yeni)* |
| **VK Video Live** *(eski VK Play Live)* | Canlı `[Drops]` | Resmî drop kampanyaları + HLS `HEAD` + izleme sinyali | Evet *(yeni)* |
| **Bilibili Live** | Takip Listesi | Oda API + en düşük kalite HLS `HEAD` | Bilibili etkinlik sayfasından |
| **Douyu** | Takip Listesi | Açık `RoomApi` canlı oda yoklaması | Douyu etkinlik sayfasından |
| **Steam Yayın** | Takip Listesi + Trend | `getbroadcastmpd` + `heartbeat` + HLS `HEAD` | Otomatik (envantere düşer) |
| **YouTube Gaming** | Takip Listesi | `api/stats/playback` + `watchtime` + HLS `HEAD` | Otomatik (bağlı hesaba) |
| **Facebook Gaming** *(fb.gg)* | Takip Listesi | Masaüstünde sessiz `PyQt6-WebEngine` (medya parçaları engelli) | Yok *(Meta Drops API kapalı)* |

> **Eklenmeyen platformlar ve araçlar:** Trovo (DNS hatası), DLive (hizmeti kapandı), OPENREC (`mellow-fan.com`'a yönleniyor), Rumble (Cloudflare `403`), TikTok LIVE (imzalı mobil API) ve Discord Quests (self-bot ban riski) eklenmemiştir. Anti-bot/CAPTCHA atlatma araçları (`undetected-chromedriver`, `curl_cffi` TLS parmak izi taklidi, Cloudflare çözücüler) ve Chrome `.crx` yüklemesi kasıtlı olarak eklenmemiştir — ayrıntılar için [durum.md](durum.md).

### Öne Çıkan Özellikler (`v1.3.0`)

- **Telefonda Tek Başına Çalışan Android Uygulaması (PC / Pi / Termux gerekmez):** Yerel Kotlin + OkHttp + WebSocket motoru **9 platformu** doğrudan Android Arka Plan Servisi (`FOREGROUND_SERVICE_DATA_SYNC`) içinde ~%99,9 kota tasarrufuyla çalıştırır; canlı bildirimden durdurma, gömülü WebView + `cookies.txt`/token yapıştırma girişi, özel izleme kuyruğu, tüm kampanya filtreleri (hesap bağlantısı gereken ve yaklaşanlar dahil), abonelik ödülü hatırlatıcıları ve Ayarlar'da isteğe bağlı Uzak Sunucu modu içerir.

- **Yenilenen Web Paneli:** *Ana Sayfa* (şu an izlenenler, ilerleme ve sıradakiler), *Keşfet* (tüm kampanyalar, arama ve filtreler), *Oyunlar* (sürükle-bırak öncelik listesi, seçim modu, gizlenen oyunlar), *Kanallar* (canlı takip edilen kanallar ve izleme kuyruğu), *Envanter* (devam edenler, alınmaya hazır olanlar, geçmiş, abonelik ödülleri) ve *Ayarlar* (değiştirdiğiniz anda kaydedilir). Telefonda da kullanılabilir.
- **Olay Tabanlı Twitch Madenciliği:** Program tek bir canlı bağlantıdan ödül ilerlemesini, yayın açılış/kapanışlarını, oyun değişikliklerini ve bonus puanları anında alır. Biten ödülü hemen alır, yayın kapanınca başka kanala geçer, daha öncelikli oyun yayına girince ona döner, ilerleme vermeyen kanalı bırakır. Bağlantı koparsa düzenli yoklamaya döner. Ayarlar'daki *Twitch canlı bildirimleri* seçeneğiyle kapatılabilir.
- **Platform Başına Birden Çok Hesap:** *Ayarlar → Hesaplar* bölümünden aynı platformun başka hesaplarını ekleyin. Hepsi aynı anda çalışır ve Ana Sayfa'da görünür. Her hesabın kendi oyun listesi, atladığı oyunlar, sırası ve çalışma biçimi vardır. Birden çok hesabın serbest olup olmadığı platformun kurallarına bağlıdır.
- **Adlı Listeler ve Sıradakiler:** Birden çok oyun listesi tutun, hangi hesabın hangisini kullanacağını seçin. Her hesabın sırasını değiştirin ya da *Sıradaki yap* deyin. Kampanya bitmeden yetişmeyecek droplar atlanır; günlük tarama alınmamış ödülleri toplar.
- **Otomatik Ödül Alma:** Biten ödüller Twitch, Kick, CHZZK, SOOP ve VK Video Live'da kendiliğinden alınır. SOOP ödül kodları *Envanter → Kodlar* sekmesine kaydedilir. SOOP ve VK'da alma yenidir, gerçek hesapla henüz denenmedi; Android motorunda yoktur.
- **Kanala Özel Ödüller (Twitch):** Bazı ödüller yalnızca belirli kanallarda ilerler. Program kanal listesinin tamamına bakar (800'den fazla kanal olsa da), ödülü veren canlı bir kanalı izler, yoksa yayıncıyı bekler. *Keşfet* kaç kanalın canlı olduğunu gösterir; *Yalnızca kanala özel* süzgeci vardır.
- **Kanal Puanları:** Hesap başına *yalnızca drop*, *drop + puan* veya *yalnızca puan*. Twitch'te bonus sandığı, izleme serisi, baskın ve isteğe bağlı ikinci kanal; *Puanlar* sayfasında Twitch ve Kick bakiyeleri. Twitch'in bildirimle gönderdiği ödül kodları *Envanter → Kodlar* sekmesinde toplanır.
- **Uyku Saati, Bildirimler ve Giriş:** Geceleri kendi saat diliminizde tüm hesapları duraklatın. Masaüstü, Discord, Telegram, ntfy ve JSON webhook bildirimleri ile günlük özet. Panel için isteğe bağlı OIDC tek oturum açma ve ilk kurulum adımları.
- **Telegram Botu ve Mini Uygulama:** Programı Telegram'dan izleyip yönetin: ilerlemeyi görün, sıradaki kampanyayı seçin, başlatıp durdurun, tarama yapın ve oyun listenizi düzenleyin. Panelin tamamı da Telegram'ın içinde açılır; yalnızca botun sahibi girebilir. Yalnızca siz (tek kullanımlık kodla bağlanırsınız) ve panelden izin verdiğiniz kişiler kullanabilir; başkaları yok sayılır. Dışarıya port açmak gerekmez.
- **Uzaktan Erişim:** Paneli Cloudflare Tunnel ile port açmadan telefonunuzdan açın. Panel şifresi ve ücretsiz [cloudflared](https://developers.cloudflare.com/tunnel/downloads/) programı gerekir. Geçici bir adres veya kendi alan adınız kullanılabilir.
- **Platform Başına Veri Kullanımı:** *Sıfır video* (varsayılan) yalnızca izleme sinyali gönderir. *En düşük kalite* yayını en küçük boyutunda HLS ile gerçekten indirir ve saklamaz: çoğu platformda saatte yaklaşık 50–300 MB. Genel bir seçim yapıp platform başına değiştirebilirsiniz (Twitch, Kick, CHZZK, SOOP, VK Video, Bilibili, Steam).
- **Kick Günlük Ödülü (deneysel, kapalı gelir):** Kick bunu otomatikleştiren hesapları yasaklayabilir. Riski size aittir.
- **Abonelik / Hediye Abonelik Ödülü Hatırlatıcısı:** Twitch (*Support a Streamer* / `fetchRewardCampaigns`), Kick (izleme dışı abonelik/hediye kuralları) ve CHZZK (`TIME_BASED` dışı koşullar) üzerindeki ücretli kampanyaları yakalar; boşa izlemek yerine **öncelikli, izlediğiniz, aktif drop'u olan veya ödül aldığınız oyunlarda** çıktığında zil menüsü, **Envanter → Abonelik ödülleri**, kampanya rozeti, masaüstü tepsi bildirimi, Discord webhook, Telegram bot ve eklenti rozetiyle uyarır.
- **Aktif Olmayan Kampanyaları Gösterme:** Aktif, **hesap bağlantısı gereken**, **yaklaşan**, **tamamlanan** ve **süresi dolan** tüm kampanyalar canlı sayaçlı filtrelerle ve doğrudan `Bağla ↗` düğmeleriyle varsayılan olarak listelenir.
- **Yalnızca İstediğinizi İzleme:** Oyunlar sayfasında iki anahtar vardır: *Yalnızca listemdeki oyunları izle* ve *Yalnızca hesabı bağlı ödülleri izle*.
- **Aynı Anda Birden Çok Ödül:** Bir oyunda en çok ödülü birlikte ilerleten yayını seçer ve hepsini Ana Sayfa'da gösterir. Twitch, hesap başına tek yayını sayar.
- **Aynı Anda Birden Çok Oyun:** Oyunlar bir hesapta sırayla izlenebilir ya da iki kanal birden denenebilir (deneysel). Program, platformun iki yayını da gerçekten sayıp saymadığını ölçer; saymıyorsa sırayla izlemeye döner. Kesin çözüm ek hesap veya platformdur.
- **Hata Denetimi:** *Ayarlar → Sistem → Hata denetimi*, Telegram'da `/denetim` ya da `python main.py --check` hesaplara, bağlantılara, bota, tünele, belleğe ve günlüğe bakar; neyin bozuk olduğunu ve nasıl düzeleceğini söyler. Hiçbir ayarı değiştirmez.
- **Steam'den Oyun Ekleme:** Herkese açık Steam profilinizdeki (giriş istemez; [ücretsiz Web API anahtarıyla](docs/wiki/Steam-API-Key.md) listenin tamamı), bağlı Steam hesabınızdaki veya bu bilgisayarda kurulu oyunları okur, kampanyalarla eşleştirir ve seçtiklerinizi listenize ekler.
- **Akıllı Seçim & Geçiş:** `ending_soonest`, `lowest_availability` sıralaması; oyun öncelik/hariç tutma listeleri; daha yüksek öncelikli kampanya canlıya geçince otomatik geçiş (+ çevrimiçi bekleme süresi); yaklaşan kampanya başlangıç zamanlayıcısı; Kick drop kapsamı (`all`, `streamers_first`, `streamers_only`, `general_only`); Kick yayıncısı oyun değiştirince otomatik kanal değiştirme; isteğe bağlı Twitch `AvailableDrops` doğrulaması; Twitch bonus kanal puanı otomatik toplama; yayıncı dili filtresi; takip edilen canlı kanallar tablosu.
- **Özel İzleme Kuyruğu:** Hedef dakikalı (`0` = sınırsız) kanal/URL kuyruğu. Süre yalnızca yayın canlıyken işler; çevrimdışı kanallar `TEKRAR` etiketiyle atlanıp sonra geri dönülür; duraklat/devam/durdur/sıfırla/sırala ve kampanya kanal modalından (avatarlarla) **tekli veya tümünü kuyruğa ekleme**.
- **Esnek Giriş & Çerez İçe Aktarma:** Twitch için kendi tarayıcınızda onaylanan kodla giriş (ekransız cihazda da çalışır), normal gömülü Chromium giriş penceresi, sitenin kendi giriş sayfasını panelin içinde gösteren pencere (ekransız cihaz ve telefon için), tek tıkla tarayıcı eklentisi, Netscape `cookies.txt` / JSON içe aktarma (yapıştır veya dosya seç), isteğe bağlı `browser-cookie3` ve ekransız cihazlar için `.env` desteği.
- **Masaüstü, Ekransız & Arayüz:** Açık/koyu tema, 8 dil (`TR`, `EN`, `FR`, `DE`, `ES`, `RU`, `PL`, `PT`), HTTP/SOCKS proxy, hesap başına ayrı proxy veya WireGuard VPN, Windows (`HKCU\...\Run`) / Linux XDG başlangıç kaydı, `--tray` / `--log` / `--version` / `--allow-multiple` CLI bayrakları, tek-örnek kilidi (`data/lock.file`), durum renkli sistem tepsisi ikonu, Kick Tarayıcı Lite seçenekleri (zorunlu sessize alma, `<video>` gizleme, mini oynatıcı, kalıcı profil) ve gizli verilerden arındırılmış hata ayıklama JSON dışa aktarımı (`/api/debug/dump`).

### Hızlı Başlangıç

- **Hazır derlemeler:** [GitHub Releases](https://github.com/yildizmurat/streamdropminer/releases) sayfasından indirin (Windows x64 `.zip`, Linux Masaüstü x64, Linux Ekransız x64/arm64, Android APK, Chrome `.zip`, Firefox `.xpi`).
  - Windows'ta ZIP'i açıp `streamdropminer.exe` dosyasını çalıştırın (`_internal/` klasörüyle birlikte aynı klasörde tutun).
- **Kaynak koddan (Masaüstü):**
  ```bash
  pip install -r requirements-desktop.txt
  python main.py --desktop
  ```
- **Kaynak koddan (Raspberry Pi / Ekransız):**
  ```bash
  pip install -r requirements-core.txt
  cp .env.example .env   # SDM_HOST=0.0.0.0, SDM_PORT=8765 ve SDM_WEB_PASSWORD ayarlayın
  python main.py --headless
  ```
  Raspberry Pi'de `sudo ./deploy/install-raspberrypi.sh` çalıştırın; bellek sınırı ve seçenekler dosyanın başındadır. İsterseniz `systemd` (`./deploy/install-linux.sh --headless --systemd`) veya Docker (`docker compose up -d --build`) ile kurun.
- **Yerel `.exe` / Linux ikili dosyası derleme:**
  ```bash
  python build/build_desktop.py             # Masaüstü (PyQt6-WebEngine dahil)
  python build/build_desktop.py --headless  # Hafif ekransız sürüm
  ```
- **Tarayıcı eklentisi derleme:** `python extension/build_extension.py`

### Dokümantasyon ve Güvenlik

- Çift dilli Wiki: [docs/wiki/Home.md](docs/wiki/Home.md) — [Kurulum](docs/wiki/Installation.md) · [Platformlar](docs/wiki/Platforms.md) · [Özellikler & Ayarlar](docs/wiki/Features-and-Configuration.md) · [Sorun Giderme](docs/wiki/Troubleshooting.md).
- Oturum verileri yalnızca yerel `data/sessions.dat` dosyasında saklanır (Windows'ta **DPAPI** ile şifreli, Linux'ta `0600` izinli) ve üçüncü taraf sunuculara gönderilmez.
- Üçüncü taraf lisansları: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Resmi olmayan web/GQL uç noktaları kullanılır; yalnızca kendi kişisel hesabınızda, sorumluluk size ait olmak üzere kullanın.
