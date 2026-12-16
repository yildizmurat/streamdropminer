# Features & Configuration / Özellikler & Ayarlar

[🇬🇧 English](#english) | [🇹🇷 Türkçe](#turkce)

---

<a id="english"></a>
## 🇬🇧 English

### Core Features
- **Priority Modes:** `ending_soonest` (default), `lowest_availability` (tightest remaining window vs. watch time), and `priority_only`.
- **Higher-Priority Preemption:** When `preempt_higher_priority` is enabled, the miner switches automatically if a higher-priority campaign comes online (after `online_delay_seconds`, default `120`).
- **Kick Drop Scope:** `all`, `streamers_first` (watch streamer-specific drops first; fall back to general when all are offline), `streamers_only`, or `general_only`.
- **Twitch Validation & Channel Points:** Optional `available_drops_check` (`DropsHighlightService_AvailableDrops`) and `auto_claim_channel_points` (claims available bonus chests).
- **Subscription Reward Reminders:** Stored in `data/sub_rewards_state.json` (seen/dismissed) so alerts never spam. Matched against your priority games, watched game, active drop games, and claimed history.
- **Custom Watch Queue:** Stored in `data/queue.json`. Set `target_minutes` (`0` = infinite). Offline entries switch to `RETRY` (retried after 3 min).
- **Kick Browser Lite Controls:** `block_segments` or `allow_lowest`, `enforce_mute`, `hide_player`, `mini_player` (400×225 always-on-top), and `persistent_profile` (`data/browser_profile/kick`).

### CLI Flags
```text
--version          Print version and exit
--env-file PATH    Custom .env file path
--host IP          Bind host (default 127.0.0.1; use 0.0.0.0 for LAN/remote)
--port PORT        Bind port (default 8765)
--headless         Server only (no GUI/browser/tray)
--desktop          Open native PyQt6-WebEngine desktop window
--tray             Start minimized in system tray
--log              Also write logs to data/streamdropminer.log (5 MB rotation)
--allow-multiple   Bypass single-instance lock (data/lock.file)
--no-browser       Do not auto-open browser on startup
--no-tray          Disable system tray icon
```

### Key `.env` Variables
See `.env.example` for the complete list:
- `SDM_HOST`, `SDM_PORT`, `SDM_DATA_DIR`, `SDM_WEB_PASSWORD`, `SDM_SESSION_SECRET`
- `SDM_HEADLESS`, `SDM_DESKTOP`, `SDM_START_TRAY`, `SDM_AUTO_START`, `SDM_ALLOW_MULTIPLE`
- `SDM_PRIORITY_MODE`, `SDM_PRIORITY_GAMES`, `SDM_EXCLUDED_GAMES`, `SDM_BROADCASTER_LANGUAGES`
- `SDM_KICK_DROP_SCOPE`, `SDM_AUTO_CLAIM`, `SDM_AUTO_CLAIM_POINTS`, `SDM_PREEMPT_HIGHER_PRIORITY`, `SDM_AVAILABLE_DROPS_CHECK`
- `SDM_REMIND_SUB_REWARDS`, `SDM_PROXY_URL`, `SDM_DISCORD_WEBHOOK`, `SDM_TELEGRAM_BOT_TOKEN`, `SDM_TELEGRAM_CHAT_ID`
- `SDM_LANGUAGE` (`tr|en|fr|de|es|ru|pl|pt`), `SDM_THEME` (`dark|light`), `SDM_LOG_LEVEL`, `SDM_LOG_TO_FILE`
- Watchlists: `SDM_STEAM_WATCH_IDS`, `SDM_SOOP_WATCH_CHANNELS`, `SDM_YOUTUBE_WATCH_CHANNELS`, `SDM_VKVIDEO_WATCH_CHANNELS`, `SDM_BILIBILI_WATCH_ROOMS`, `SDM_DOUYU_WATCH_ROOMS`, `SDM_FACEBOOK_WATCH_CHANNELS`

---

<a id="turkce"></a>
## 🇹🇷 Türkçe

### Temel Özellikler
- **Öncelik Modları:** `ending_soonest` (varsayılan), `lowest_availability` (en sıkışık kalan süre oranı) ve `priority_only` (sadece öncelikliler).
- **Yüksek Öncelikli Geçiş:** `preempt_higher_priority` açıkken daha üst sıradaki bir kampanya canlıya geçtiğinde (`online_delay_seconds` sonrasında, varsayılan `120` sn) otomatik geçiş yapılır.
- **Kick Drop Kapsamı:** `all`, `streamers_first` (önce yayıncı drop'ları, hepsi çevrimdışıysa genel), `streamers_only` veya `general_only`.
- **Twitch Doğrulama & Kanal Puanı:** İsteğe bağlı `available_drops_check` (`DropsHighlightService_AvailableDrops`) ve `auto_claim_channel_points` (bonus puan sandıklarını otomatik toplar).
- **Abonelik Ödülü Hatırlatmaları:** Tekrar bildirim yapmaması için `data/sub_rewards_state.json` içinde saklanır; öncelikli oyunlar, izlenen oyun, aktif drop oyunları ve kazanılmış ödül geçmişiyle eşleştirilir.
- **Özel İzleme Kuyruğu:** `data/queue.json` içinde saklanır. `target_minutes` (`0` = sınırsız). Çevrimdışı öğeler `TEKRAR` durumuna alınır (3 dk sonra yeniden denenir).
- **Kick Tarayıcı Lite Kontrolleri:** `block_segments` veya `allow_lowest`, `enforce_mute`, `hide_player`, `mini_player` (400×225 her zaman üstte) ve `persistent_profile` (`data/browser_profile/kick`).

### CLI Bayrakları
```text
--version          Sürümü yazdırır ve çıkar
--env-file YOL     Özel .env dosya yolu
--host IP          Dinlenecek IP (varsayılan 127.0.0.1; ağdan erişim için 0.0.0.0)
--port PORT        Port numarası (varsayılan 8765)
--headless         Yalnızca sunucu (GUI/tarayıcı/tepsi yok)
--desktop          Yerel PyQt6-WebEngine masaüstü penceresini açar
--tray             Sistem tepsisinde küçültülmüş başlatır
--log              Günlükleri data/streamdropminer.log dosyasına da yazar (5 MB rotasyon)
--allow-multiple   Tek-örnek kilidini (data/lock.file) atlar
--no-browser       Açılışta tarayıcıyı otomatik açmaz
--no-tray          Sistem tepsisi ikonunu kapatır
```

### Temel `.env` Değişkenleri
Tam liste için `.env.example` dosyasına bakın:
- `SDM_HOST`, `SDM_PORT`, `SDM_DATA_DIR`, `SDM_WEB_PASSWORD`, `SDM_SESSION_SECRET`
- `SDM_HEADLESS`, `SDM_DESKTOP`, `SDM_START_TRAY`, `SDM_AUTO_START`, `SDM_ALLOW_MULTIPLE`
- `SDM_PRIORITY_MODE`, `SDM_PRIORITY_GAMES`, `SDM_EXCLUDED_GAMES`, `SDM_BROADCASTER_LANGUAGES`
- `SDM_KICK_DROP_SCOPE`, `SDM_AUTO_CLAIM`, `SDM_AUTO_CLAIM_POINTS`, `SDM_PREEMPT_HIGHER_PRIORITY`, `SDM_AVAILABLE_DROPS_CHECK`
- `SDM_REMIND_SUB_REWARDS`, `SDM_PROXY_URL`, `SDM_DISCORD_WEBHOOK`, `SDM_TELEGRAM_BOT_TOKEN`, `SDM_TELEGRAM_CHAT_ID`
- `SDM_LANGUAGE` (`tr|en|fr|de|es|ru|pl|pt`), `SDM_THEME` (`dark|light`), `SDM_LOG_LEVEL`, `SDM_LOG_TO_FILE`
- Takip listeleri: `SDM_STEAM_WATCH_IDS`, `SDM_SOOP_WATCH_CHANNELS`, `SDM_YOUTUBE_WATCH_CHANNELS`, `SDM_VKVIDEO_WATCH_CHANNELS`, `SDM_BILIBILI_WATCH_ROOMS`, `SDM_DOUYU_WATCH_ROOMS`, `SDM_FACEBOOK_WATCH_CHANNELS`
