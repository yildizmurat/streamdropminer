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
| **SOOP** *(ex-AfreecaTV)* | Live `[Drops]` | `is_drops=1` live discovery + lightweight polling | Via SOOP Inventory |
| **VK Video Live** *(ex-VK Play Live)* | Live `[Drops]` | Homepage/watchlist discovery + HLS `HEAD` | `live.vkvideo.ru/app/drops` |
| **Bilibili Live** | Watchlist | Room API + lowest-quality HLS `HEAD` | Via Bilibili event page |
| **Douyu** | Watchlist | Public `RoomApi` live polling | Via Douyu event page |
| **Steam Broadcast** | Watchlist + Trending | `getbroadcastmpd` + `heartbeat` + HLS `HEAD` | Automatic (inventory) |
| **YouTube Gaming** | Watchlist | `api/stats/playback` + `watchtime` + HLS `HEAD` | Automatic (linked account) |
| **Facebook Gaming** *(fb.gg)* | Watchlist | Desktop muted `PyQt6-WebEngine` (media segments blocked) | None *(Meta retired Drops API)* |

> **Note on excluded platforms & tools:** Trovo (DNS unreachable), DLive (discontinued), OPENREC (redirects to `mellow-fan.com`), Rumble (Cloudflare `HTTP 403`), TikTok LIVE (signed mobile API), and Discord Quests (self-bot risk) are not included. Anti-bot/CAPTCHA bypass tools (`undetected-chromedriver`, `curl_cffi` TLS impersonation, Cloudflare solvers) and Chrome `.crx` loading are intentionally **not** included — see [durum.md](durum.md).

### Key Features (`v1.2.0`)

- **Standalone Android App (No PC / Pi / Termux required):** Native Kotlin + OkHttp + WebSocket engine runs **9 platforms** directly inside an Android Foreground Service (`FOREGROUND_SERVICE_DATA_SYNC`) with ~99.9% bandwidth savings, live notification controls, embedded WebView + `cookies.txt`/token paste login, custom watch queue, all-campaign filters (including unlinked & upcoming), subscription reward reminders, and optional Remote Server mode in Settings.

- **Subscription / Gift-Sub Reward Reminders:** Detects Twitch *Support a Streamer* (`fetchRewardCampaigns`), Kick non-watch subscription/gift rules, and CHZZK non-`TIME_BASED` rewards. Instead of wasting watch time, it alerts you when matching campaigns exist for your priority, watched, active-drop, or recently claimed games (web banner, **Sub Rewards** tab, campaign badge, tray notification, Discord webhook, Telegram bot, and extension badge).
- **All Campaigns Visible (including Inactive):** Shows active, **unlinked / account-link-required**, **upcoming**, **finished**, and **expired** campaigns with live pill counts, clear badges, and direct account-linking buttons.
- **Smart Scheduling & Switching:** `ending_soonest`, `lowest_availability`, and `priority_only` modes; game priority & exclusion lists; higher-priority preemption with configurable online delay; upcoming campaign wake-up scheduler; Kick drop scope (`all`, `streamers_first`, `streamers_only`, `general_only`); automatic switch when a Kick streamer changes games; optional Twitch `AvailableDrops` validation; Twitch bonus Channel Points auto-claim; broadcaster language filter; tracked live channels table.
- **Custom Watch Queue:** Add any channel/URL with a target minute limit (`0` = unlimited). Elapsed time ticks only while live; offline channels are flagged `RETRY` and revisited later; supports pause/resume/stop/reset/reorder and **Add single / Add all channels** straight from campaign modals (with avatars).
- **Flexible Login & Cookie Import:** Normal embedded Chromium login window, one-click companion browser extension, Netscape `cookies.txt` / JSON import (paste or file upload), optional local `browser-cookie3` import, or `.env` variables for headless devices.
- **Desktop, Headless & UI Polish:** Dark/Light theme, 8 UI languages (`TR`, `EN`, `FR`, `DE`, `ES`, `RU`, `PL`, `PT`), HTTP/SOCKS proxy support, Windows/Linux OS autostart, `--tray` / `--log` / `--version` / `--allow-multiple` CLI flags, single-instance lock (`data/lock.file`), state-colored tray icon, Kick Browser Lite controls (enforce mute, hide `<video>`, always-on-top mini player, persistent profile), and redacted JSON debug dump (`/api/debug/dump`).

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
  Or install as a `systemd` service (`./deploy/install-linux.sh --headless --systemd`) or run with Docker (`docker compose up -d --build`).
- **Build Windows/Linux executable locally:**
  ```bash
  python build/build_desktop.py             # Desktop (includes PyQt6-WebEngine)
  python build/build_desktop.py --headless  # Lightweight headless binary
  ```
- **Build browser extensions:** `python extension/build_extension.py`

### Documentation & Security

- Full bilingual wiki: [docs/wiki/Home.md](docs/wiki/Home.md) — [Installation](docs/wiki/Installation.md) · [Platforms](docs/wiki/Platforms.md) · [Features & Config](docs/wiki/Features-and-Configuration.md) · [Troubleshooting](docs/wiki/Troubleshooting.md).
- Credentials are stored locally in `data/sessions.dat` (encrypted with **Windows DPAPI** on Windows, `0600` permissions on POSIX) and never sent to third-party servers.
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
| **SOOP** *(eski AfreecaTV)* | Canlı `[Drops]` | `is_drops=1` canlı yayın keşfi + düşük boyutlu yoklama | SOOP Envanteri'nden |
| **VK Video Live** *(eski VK Play Live)* | Canlı `[Drops]` | Ana sayfa/takip listesi + HLS `HEAD` | `live.vkvideo.ru/app/drops` |
| **Bilibili Live** | Takip Listesi | Oda API + en düşük kalite HLS `HEAD` | Bilibili etkinlik sayfasından |
| **Douyu** | Takip Listesi | Açık `RoomApi` canlı oda yoklaması | Douyu etkinlik sayfasından |
| **Steam Yayın** | Takip Listesi + Trend | `getbroadcastmpd` + `heartbeat` + HLS `HEAD` | Otomatik (envantere düşer) |
| **YouTube Gaming** | Takip Listesi | `api/stats/playback` + `watchtime` + HLS `HEAD` | Otomatik (bağlı hesaba) |
| **Facebook Gaming** *(fb.gg)* | Takip Listesi | Masaüstünde sessiz `PyQt6-WebEngine` (medya parçaları engelli) | Yok *(Meta Drops API kapalı)* |

> **Eklenmeyen platformlar ve araçlar:** Trovo (DNS hatası), DLive (hizmeti kapandı), OPENREC (`mellow-fan.com`'a yönleniyor), Rumble (Cloudflare `403`), TikTok LIVE (imzalı mobil API) ve Discord Quests (self-bot ban riski) eklenmemiştir. Anti-bot/CAPTCHA atlatma araçları (`undetected-chromedriver`, `curl_cffi` TLS parmak izi taklidi, Cloudflare çözücüler) ve Chrome `.crx` yüklemesi kasıtlı olarak eklenmemiştir — ayrıntılar için [durum.md](durum.md).

### Öne Çıkan Özellikler (`v1.2.0`)

- **Telefonda Tek Başına Çalışan Android Uygulaması (PC / Pi / Termux gerekmez):** Yerel Kotlin + OkHttp + WebSocket motoru **9 platformu** doğrudan Android Arka Plan Servisi (`FOREGROUND_SERVICE_DATA_SYNC`) içinde ~%99,9 kota tasarrufuyla çalıştırır; canlı bildirimden durdurma, gömülü WebView + `cookies.txt`/token yapıştırma girişi, özel izleme kuyruğu, tüm kampanya filtreleri (hesap bağlantısı gereken ve yaklaşanlar dahil), abonelik ödülü hatırlatıcıları ve Ayarlar'da isteğe bağlı Uzak Sunucu modu içerir.

- **Abonelik / Hediye Abonelik Ödülü Hatırlatıcısı:** Twitch (*Support a Streamer* / `fetchRewardCampaigns`), Kick (izleme dışı abonelik/hediye kuralları) ve CHZZK (`TIME_BASED` dışı koşullar) üzerindeki ücretli kampanyaları yakalar; boşa izlemek yerine **öncelikli, izlediğiniz, aktif drop'u olan veya ödül aldığınız oyunlarda** çıktığında web paneli banner'ı, **Abonelik** sekmesi, kampanya rozeti, masaüstü tepsi bildirimi, Discord webhook, Telegram bot ve eklenti rozetiyle uyarır.
- **Aktif Olmayan Kampanyaları Gösterme:** Aktif, **hesap bağlantısı gereken**, **yaklaşan**, **tamamlanan** ve **süresi dolan** tüm kampanyalar canlı sayaçlı filtrelerle ve doğrudan `Bağla ↗` düğmeleriyle varsayılan olarak listelenir.
- **Akıllı Seçim & Geçiş:** `ending_soonest`, `lowest_availability`, `priority_only` modları; oyun öncelik/hariç tutma listeleri; daha yüksek öncelikli kampanya canlıya geçince otomatik geçiş (+ çevrimiçi bekleme süresi); yaklaşan kampanya başlangıç zamanlayıcısı; Kick drop kapsamı (`all`, `streamers_first`, `streamers_only`, `general_only`); Kick yayıncısı oyun değiştirince otomatik kanal değiştirme; isteğe bağlı Twitch `AvailableDrops` doğrulaması; Twitch bonus kanal puanı otomatik toplama; yayıncı dili filtresi; takip edilen canlı kanallar tablosu.
- **Özel İzleme Kuyruğu:** Hedef dakikalı (`0` = sınırsız) kanal/URL kuyruğu. Süre yalnızca yayın canlıyken işler; çevrimdışı kanallar `TEKRAR` etiketiyle atlanıp sonra geri dönülür; duraklat/devam/durdur/sıfırla/sırala ve kampanya kanal modalından (avatarlarla) **tekli veya tümünü kuyruğa ekleme**.
- **Esnek Giriş & Çerez İçe Aktarma:** Normal gömülü Chromium giriş penceresi, tek tıkla tarayıcı eklentisi, Netscape `cookies.txt` / JSON içe aktarma (yapıştır veya dosya seç), isteğe bağlı `browser-cookie3` ve ekransız cihazlar için `.env` desteği.
- **Masaüstü, Ekransız & Arayüz:** Açık/koyu tema, 8 dil (`TR`, `EN`, `FR`, `DE`, `ES`, `RU`, `PL`, `PT`), HTTP/SOCKS proxy, Windows (`HKCU\...\Run`) / Linux XDG başlangıç kaydı, `--tray` / `--log` / `--version` / `--allow-multiple` CLI bayrakları, tek-örnek kilidi (`data/lock.file`), durum renkli sistem tepsisi ikonu, Kick Tarayıcı Lite seçenekleri (zorunlu sessize alma, `<video>` gizleme, mini oynatıcı, kalıcı profil) ve gizli verilerden arındırılmış hata ayıklama JSON dışa aktarımı (`/api/debug/dump`).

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
  İsterseniz `systemd` (`./deploy/install-linux.sh --headless --systemd`) veya Docker (`docker compose up -d --build`) ile kurun.
- **Yerel `.exe` / Linux ikili dosyası derleme:**
  ```bash
  python build/build_desktop.py             # Masaüstü (PyQt6-WebEngine dahil)
  python build/build_desktop.py --headless  # Hafif ekransız sürüm
  ```
- **Tarayıcı eklentisi derleme:** `python extension/build_extension.py`

### Dokümantasyon ve Güvenlik

- Çift dilli Wiki: [docs/wiki/Home.md](docs/wiki/Home.md) — [Kurulum](docs/wiki/Installation.md) · [Platformlar](docs/wiki/Platforms.md) · [Özellikler & Ayarlar](docs/wiki/Features-and-Configuration.md) · [Sorun Giderme](docs/wiki/Troubleshooting.md).
- Oturum verileri yalnızca yerel `data/sessions.dat` dosyasında saklanır (Windows'ta **DPAPI** ile şifreli, Linux'ta `0600` izinli) ve üçüncü taraf sunuculara gönderilmez.
- Resmi olmayan web/GQL uç noktaları kullanılır; yalnızca kendi kişisel hesabınızda, sorumluluk size ait olmak üzere kullanın.
