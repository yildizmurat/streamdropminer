# Features & Configuration / Özellikler & Ayarlar

[🇬🇧 English](#english) | [🇹🇷 Türkçe](#turkce)

---

<a id="english"></a>
## 🇬🇧 English

### Core Features
- **Order:** `ending_soonest` (default) or `lowest_availability` (tightest remaining window vs. watch time). The old `priority_only` value is still accepted and turns `only_listed_games` on.
- **Only My Games:** `only_listed_games` (default off) never watches a game outside your list, in either order. It also applies when watching for channel points, except for accounts in points-only mode and channels you added on the Points page.
- **Only Linked Rewards:** `skip_unlinked_campaigns` (default on) skips campaigns whose game account is not linked.
- **Several Drops at Once:** `multi_drop` (default on) prefers the stream that progresses the most drops of a game. Home lists every drop that moves together; `~` marks an estimate that the next scan confirms. Twitch counts one stream per account.
- **Several Games at Once:** `multi_game` (default `off`) decides how drops of different games share one account. `turns` watches each game for `multi_game_minutes` (default 30) and then moves on; minutes already earned are kept by the platform. A drop that is almost done, or that could not finish after a pause, is not left. `two` (experimental) also opens a channel of a second game on Twitch and Kick. Because both platforms say only one stream counts, the app measures it (in a test on 29 December 2026 Twitch counted only one): after 20 minutes it compares the minutes both games received with the time that passed, twice. If only one stream was counted it closes the second channel, takes turns instead and tries again after a week, or as soon as you choose the option again. A campaign you picked by hand is watched to its end first. In *Browser Lite* mode Kick always takes turns. For real parallel progress add another account or platform.
- **Steam Library:** **Games → Add from Steam** reads your public Steam profile, the connected Steam account or the games installed on this computer. The profile address alone needs no sign-in and no browser but finds only the games on your open pages; with a [free Web API key](Steam-API-Key) or a connected account the whole list is read. When only the profile is used, games with live drops are also checked one by one in the background. Nothing is added until you pick it. Family-shared games are not included.
- **Adding Accounts:** **Add account** on Home or in **Settings → Accounts**. A code login adds the account you approve the code with, so approve it in a private window if another account is signed in.
- **Higher-Priority Preemption:** When `preempt_higher_priority` is enabled, the miner switches automatically if a higher-priority campaign comes online (after `online_delay_seconds`, default `120`).
- **Twitch Live Updates:** `realtime_updates` (default on) opens a live connection for drop progress, stream online/offline, game changes and channel points. When it is off or unavailable, the miner polls at regular intervals as before.
- **Tracked Channels:** Channels for your highest-ranked games are kept ready so switching needs no new search. `connection_quality` (1–6) sets how many. A higher-priority game that goes live is switched to after `online_delay_seconds`. In the same game, a campaign tied to specific streamers goes first because it advances the general campaign too.
- **Several Accounts:** Up to 10 accounts per platform (*Settings → Accounts → Add another Twitch account*). Account keys are `twitch`, `twitch:2`, … in the API. Each account keeps its own session and browser profile. By default accounts share your network. Check the platform's rules first.
- **Proxy or VPN per Account:** *Settings → Accounts → Connection and IP* gives each account its own way out: the general setting, a direct connection, its own HTTP/SOCKS proxy (user name and password allowed) or its own WireGuard VPN. *Show visible IP* tells which address the sites see. If the proxy or VPN is down the account waits; it never falls back to your own IP. The VPN needs [`wireproxy`](https://github.com/windtf/wireproxy) on the device (`SDM_WIREPROXY` if it is not on the PATH) and changes nothing in the system's network settings. OpenVPN is not supported.
- **Per-Account Preferences:** Mining mode (`drops`, `drops_points`, `points`), game list, skipped games and preferred channels for points.
- **Named Lists:** Create them on *Games*. An account uses the main list unless you pick another one.
- **Up Next:** Move a campaign up or down, or use *Mine next* to put it right behind the current one. The order you set is kept until you choose *Back to automatic order*.
- **`skip_unfinishable`** (default on): rewards that need more time than the campaign has left are skipped.
- **`auto_claim`** (default on): finished rewards are claimed on Twitch, Kick, CHZZK, SOOP and VK Video Live. Turning it on also collects rewards that are already waiting. See [Platforms](Platforms.md) for the rest.
- **`daily_claim_sweep`** (default on): once a day every connected account is checked for unclaimed drops. For a drop that needs a linked game account you get one notice; it stays under *Needs account link* and is claimed after you link it.
- **Channel Points:** When no drop is available, live channels you follow are watched for points. `twitch_watch_streaks` watches each new stream for a short time, `twitch_follow_raids` joins raids, `twitch_second_channel` (default off) watches one more channel for points only.
- **Reward Codes:** `twitch_collect_codes` reads codes from your Twitch notifications into *Inventory → Codes*. Codes from claimed SOOP rewards are kept there too (`data/reward_codes.json`, stored as plain text on your device).
- **Sleep Window:** `sleep_enabled`, `sleep_start`, `sleep_end`, `timezone`. An account you start by hand during the window keeps running.
- **Alerts:** Desktop, Discord, Telegram, ntfy and a JSON webhook (`event`, `title`, `message`, …), plus `daily_summary`.
- **Telegram Bot:** In **Settings → Notifications → Telegram bot**, paste the token from [@BotFather](https://t.me/BotFather), press **Connect my chat** and tap **Start** in Telegram. The code works once and expires after 10 minutes.
  - Commands: `/status`, `/next`, `/drops`, `/points`, `/games`, `/add <game>`, `/remove <game>`, `/run`, `/stop`, `/scan`, `/check` (owner only), `/help`. Turkish names work too (`/durum`, `/siradakiler`, …).
  - `telegram_commands` (default off, turned on when you connect a chat) accepts commands from that private chat and from allowed users. Groups and channels can receive alerts but not send commands.
  - **Allowed users** (`telegram_allowed_users`): nobody else gets a reply. When someone without access writes to the bot, they appear under *Waiting for access* in the panel, where you can allow or ignore them. You can also enter a numeric user ID; `@usernames` are not accepted because they can pass to someone else. Allowed users can use every command except seeing the remote panel address, and access ends as soon as you remove them.
  - Use a separate bot for each running copy; Telegram lets only one program listen to a bot. Commands older than 5 minutes are ignored.
  - When remote access is on, the bot sends you the panel address. `/panel` shows it again, refreshes it and restarts this app's own tunnel (other tunnels on the device are not touched).
  - **Mini App:** while the tunnel is on, the *Panel* button next to the message box opens the full panel inside Telegram without a password. Telegram signs who opened it; only the owner's chat is accepted, allowed users are not. It works in the Telegram apps for phones and computers, not in Telegram Web.
  - **Groups:** the bot does not work in groups or channels and leaves when it is added, unless you chose that group for alerts. To block adding it at all, send `/setjoingroups` to @BotFather and choose *Disable*.
  - `/watching` turns stream watching off or on. When it is off (`watching_enabled`), only the bot and the panel run, also after a restart.
- **Problem Check:** *Settings → System → Problem check* tests the data folder, disk, memory limit, internet, clock, Telegram bot, tunnel address, Steam key, log and every account (sign-in, its own proxy or VPN, watching, waiting drops). Problems come first. The same check runs with `/check` in Telegram and with `python main.py --check`, which asks the running app and exits with `0` (fine), `1` (errors) or `2` (app not reachable). It changes no setting and does not interrupt watching.
- **Sign-in Window inside the Panel:** When you open the panel from another device, or the app runs without a screen, *Open sign-in window* shows the site's real sign-in page inside the panel. The page runs in a temporary browser on the device running the app; you sign in yourself, then the browser and its profile are removed. Passwords are neither stored nor logged. The device needs Chromium, Chrome, Edge or Brave (Raspberry Pi / Debian: `sudo apt install chromium xvfb`; measured with a 512 MB service limit). Twitch uses its code sign-in instead.
- **Remote Access (Cloudflare Tunnel):** Install `cloudflared` (Windows: `winget install --id Cloudflare.cloudflared`), then in **Settings → System → Remote access** set a panel password and turn on **Open the panel over the internet**.
  - `remote_access` (default off) never opens without a panel password or OIDC. The password is stored only as a salted scrypt hash in `data/.panel_password`. The window on the same computer does not ask for it, unless `SDM_HOST` opens the panel to your network. `SDM_WEB_PASSWORD` in `.env` takes precedence and is asked everywhere.
  - Without a token you get a quick tunnel: a random `https://….trycloudflare.com` address that changes at every start. Cloudflare offers these for testing, with no uptime guarantee.
  - `tunnel_token` keeps one address on your own domain. In the Cloudflare dashboard create a tunnel, add a hostname whose service URL is `http://localhost:8766` (`tunnel_port`), and paste its token. The token is passed to `cloudflared` as an environment variable, not on the command line.
  - After 5 wrong passwords in 15 minutes that address has to wait; all remote attempts together are limited to 60. Changing the password signs out every remote session.
  - The Docker image does not include `cloudflared`. Point your own `cloudflared` container at the panel port instead; requests arriving through Cloudflare are always asked for the password.
- **Kick Daily Reward:** `kick_daily_reward` (experimental, default off). Kick may ban accounts that automate this.
- **Panel Sign-in with OIDC:** Set `SDM_OIDC_ISSUER`, `SDM_OIDC_CLIENT_ID`, `SDM_OIDC_CLIENT_SECRET` and `SDM_OIDC_ALLOWED`. Register `<panel URL>/api/panel-auth/oidc/callback` as the redirect address. Behind a reverse proxy also set `SDM_PUBLIC_URL`. Only verified e-mail addresses or `sub` values on the allowed list get in.
- **Data Usage:** `data_mode` is `zero` (default, watch signals only) or `lowest` (the stream is downloaded over HLS at its lowest quality and discarded). `platform_data_modes` overrides it per platform, for example `{"kick": "lowest"}`; extra accounts follow their platform.
  - Measured on public streams: CHZZK 144p about 55 MB per hour, Kick 160p 100 MB, Twitch 160p 125 MB, SOOP 125 MB, VK Video 240p 265 MB. Bilibili (signed out) and some Steam broadcasts offer a single quality and can use 0.8–1.8 GB per hour.
  - Watch signals continue in both modes. If the video cannot be fetched, the miner keeps signalling, shows it on Home and retries. The optional second Twitch channel never downloads video.
  - YouTube, Douyu and Facebook provide no usable HLS address, so they always send signals only.
- **Channel-Only Drops (Twitch):** `twitch_drop_scope` is `streamers_first` (default), `all`, `streamers_only` or `general_only`.
  - `streamers_first` watches a channel-only campaign as soon as one of its channels is live, because general campaigns can be watched at any time. Your game list, manual order and pinned campaign still come first. `all` mixes both kinds by end date.
  - Every channel on the list is checked, 100 per request. A channel counts only if it is live in the campaign's game.
  - Twitch reports a channel-only campaign only while its streamer is live. The app keeps known ones in `data/campaign_memory.json` until they end, so a restart does not lose them. A campaign whose streamer has never been live while the app was scanning cannot be seen.
  - The *channels* button on a campaign lists who is live now; use *Watch* to pin one channel.
- **Kick Drop Scope:** `all`, `streamers_first` (watch streamer-specific drops first; fall back to general when all are offline), `streamers_only`, or `general_only`.
- **Twitch Validation & Channel Points:** Optional `available_drops_check` (`DropsHighlightService_AvailableDrops`) and `auto_claim_channel_points` (claims available bonus chests).
- **Subscription Reward Reminders:** Stored in `data/sub_rewards_state.json` (seen/dismissed) so alerts never spam. Matched against your priority games, watched game, active drop games, and claimed history.
- **Custom Watch Queue:** Stored in `data/queue.json`. Set `target_minutes` (`0` = infinite). Offline entries switch to `RETRY` (retried after 3 min).
- **Kick Browser Lite Controls:** The embedded browser always blocks video; with `lowest` the miner downloads it over HLS itself. Options: `enforce_mute`, `hide_player`, `mini_player` (400×225 always-on-top), and `persistent_profile` (`data/browser_profile/kick`).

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
- `SDM_HEADLESS`, `SDM_DESKTOP`, `SDM_START_TRAY`, `SDM_AUTO_START`, `SDM_WATCHING`, `SDM_BROWSER`, `SDM_ALLOW_MULTIPLE`
- `SDM_PRIORITY_MODE`, `SDM_ONLY_LISTED_GAMES`, `SDM_ONLY_LINKED_REWARDS`, `SDM_PRIORITY_GAMES`, `SDM_EXCLUDED_GAMES`, `SDM_BROADCASTER_LANGUAGES`
- `SDM_TWITCH_DROP_SCOPE`, `SDM_KICK_DROP_SCOPE`, `SDM_AUTO_CLAIM`, `SDM_AUTO_CLAIM_POINTS`, `SDM_PREEMPT_HIGHER_PRIORITY`, `SDM_AVAILABLE_DROPS_CHECK`, `SDM_REALTIME_UPDATES`
- `SDM_DATA_MODE` (`zero|lowest`), `SDM_PLATFORM_DATA_MODES` (`twitch=lowest,kick=zero`), `SDM_REMIND_SUB_REWARDS`, `SDM_PROXY_URL`, `SDM_DISCORD_WEBHOOK`, `SDM_TELEGRAM_BOT_TOKEN`, `SDM_TELEGRAM_CHAT_ID`, `SDM_TELEGRAM_COMMANDS`, `SDM_TELEGRAM_ALLOWED_USERS` (`123456789=Ali,987654321`), `SDM_REMOTE_ACCESS`, `SDM_TUNNEL_TOKEN`, `SDM_TUNNEL_PORT`, `SDM_CLOUDFLARED`, `SDM_NTFY_URL`, `SDM_NTFY_TOKEN`, `SDM_JSON_WEBHOOK`, `SDM_TIMEZONE`
- `SDM_OIDC_ISSUER`, `SDM_OIDC_CLIENT_ID`, `SDM_OIDC_CLIENT_SECRET`, `SDM_OIDC_ALLOWED`, `SDM_PUBLIC_URL`
- `SDM_LANGUAGE` (`tr|en|fr|de|es|ru|pl|pt`), `SDM_THEME` (`dark|light`), `SDM_LOG_LEVEL`, `SDM_LOG_TO_FILE`
- Watchlists: `SDM_STEAM_WATCH_IDS`, `SDM_SOOP_WATCH_CHANNELS`, `SDM_YOUTUBE_WATCH_CHANNELS`, `SDM_VKVIDEO_WATCH_CHANNELS`, `SDM_BILIBILI_WATCH_ROOMS`, `SDM_DOUYU_WATCH_ROOMS`, `SDM_FACEBOOK_WATCH_CHANNELS`

---

<a id="turkce"></a>
## 🇹🇷 Türkçe

### Temel Özellikler
- **Sıralama:** `ending_soonest` (varsayılan) veya `lowest_availability` (en sıkışık kalan süre oranı). Eski `priority_only` değeri hâlâ kabul edilir ve `only_listed_games` ayarını açar.
- **Yalnızca Oyunlarım:** `only_listed_games` (varsayılan kapalı) hangi sıralama seçili olursa olsun listenizde olmayan oyunu izlemez. Kanal puanı için izlerken de geçerlidir; yalnızca puan toplayan hesaplar ve Puanlar sayfasında eklediğiniz kanallar hariçtir.
- **Yalnızca Bağlı Ödüller:** `skip_unlinked_campaigns` (varsayılan açık) oyun hesabı bağlı olmayan kampanyaları atlar.
- **Birden Çok Ödül:** `multi_drop` (varsayılan açık) bir oyunda en çok ödülü ilerleten yayını seçer. Birlikte ilerleyen ödüllerin tümü Ana Sayfa'da listelenir; `~` işareti sonraki taramada kesinleşecek tahmini gösterir. Twitch, hesap başına tek yayını sayar.
- **Aynı Anda Birden Çok Oyun:** `multi_game` (varsayılan `off`) farklı oyunların ödüllerinin bir hesabı nasıl paylaşacağını belirler. `turns` her oyunu `multi_game_minutes` (varsayılan 30) dakika izleyip sıradakine geçer; biriken dakikaları platform saklar. Bitmek üzere olan ya da ara verilirse yetişmeyecek ödül bırakılmaz. `two` (deneysel) Twitch ve Kick'te ikinci bir oyunun kanalını da açar. İki platform da tek yayının sayıldığını söylediği için program sonucu ölçer (29 Aralık 2026'daki denemede Twitch yalnızca birini saydı): 20 dakika sonra iki oyunun aldığı dakikaları geçen süreyle karşılaştırır ve bunu iki kez yapar. Tek yayın sayıldıysa ikinci kanalı kapatır, oyunları sırayla izler; bir hafta sonra ya da siz seçeneği yeniden seçince tekrar dener. Elle seçtiğiniz kampanya önce sonuna kadar izlenir. Kick *Tarayıcı Lite* modunda oyunlar hep sırayla izlenir. Gerçekten aynı anda ilerlemesi için ek hesap veya platform ekleyin.
- **Steam Kitaplığı:** **Oyunlar → Steam'den ekle**, herkese açık Steam profilinizdeki, bağlı Steam hesabınızdaki veya bu bilgisayarda kurulu oyunları okur. Yalnızca profil adresi giriş ve tarayıcı istemez ama açık sayfalarınızda geçen oyunları bulur; [ücretsiz Web API anahtarı](Steam-API-Key) ya da bağlı hesapla listenin tamamı okunur. Yalnızca profil kullanılırken, ödülü olan oyunlara arka planda tek tek de bakılır. Siz seçmeden hiçbir oyun eklenmez. Aile paylaşımındaki oyunlar listede yer almaz.
- **Hesap Ekleme:** Ana Sayfa'daki veya **Ayarlar → Hesaplar** bölümündeki **Hesap ekle** düğmesi. Kodla girişte kodu hangi hesapla onaylarsanız o eklenir; tarayıcınızda başka hesap açıksa kodu gizli pencerede onaylayın.
- **Yüksek Öncelikli Geçiş:** `preempt_higher_priority` açıkken daha üst sıradaki bir kampanya canlıya geçtiğinde (`online_delay_seconds` sonrasında, varsayılan `120` sn) otomatik geçiş yapılır.
- **Twitch Canlı Bildirimleri:** `realtime_updates` (varsayılan açık) ödül ilerlemesi, yayın açılış/kapanışı, oyun değişikliği ve kanal puanları için canlı bağlantı açar. Kapalıysa veya kurulamıyorsa program eskisi gibi düzenli aralıklarla yoklar.
- **Takip Edilen Kanallar:** Listenizin üst sırasındaki oyunların kanalları hazır tutulur, geçişte yeniden arama yapılmaz. Sayıyı `connection_quality` (1–6) belirler. Daha öncelikli bir oyun yayına girince `online_delay_seconds` sonra ona geçilir. Aynı oyunda belirli yayıncılara bağlı kampanya öne alınır, çünkü genel kampanyayı da birlikte ilerletir.
- **Birden Çok Hesap:** Platform başına en fazla 10 hesap (*Ayarlar → Hesaplar → Başka Twitch hesabı ekle*). API'de hesap anahtarları `twitch`, `twitch:2`, … biçimindedir. Her hesabın oturumu ve tarayıcı profili ayrıdır. Hesaplar varsayılan olarak aynı ağı kullanır. Önce platformun kurallarına bakın.
- **Hesap Başına Proxy veya VPN:** *Ayarlar → Hesaplar → Bağlantı ve IP* her hesaba ayrı bir çıkış verir: genel ayar, doğrudan bağlantı, kendi HTTP/SOCKS proxy'si (kullanıcı adı ve parola olabilir) ya da kendi WireGuard VPN'i. *Görünen IP'yi göster*, sitelerin gördüğü adresi ölçer. Proxy ya da VPN çalışmıyorsa hesap bekler, asıl IP adresinize dönmez. VPN için cihazda [`wireproxy`](https://github.com/windtf/wireproxy) gerekir (PATH'te değilse `SDM_WIREPROXY`); sistemin ağ ayarlarını değiştirmez. OpenVPN desteklenmez.
- **Hesap Tercihleri:** Çalışma biçimi (`drops`, `drops_points`, `points`), oyun listesi, atlanan oyunlar ve puan için öncelikli kanallar.
- **Adlı Listeler:** *Oyunlar* sayfasında oluşturulur. Başka liste seçilmeyen hesap ana listeyi kullanır.
- **Sıradakiler:** Kampanyayı yukarı ya da aşağı taşıyın veya *Sıradaki yap* ile şu ankinin hemen arkasına alın. Verdiğiniz sıra, *Otomatik sıraya dön* diyene kadar korunur.
- **`skip_unfinishable`** (varsayılan açık): kampanyanın kalan süresine sığmayan ödüller atlanır.
- **`auto_claim`** (varsayılan açık): biten ödüller Twitch, Kick, CHZZK, SOOP ve VK Video Live'da kendiliğinden alınır. Ayarı açtığınızda bekleyen ödüller de hemen alınır. Diğer platformlar için [Platformlar](Platforms.md) sayfasına bakın.
- **`daily_claim_sweep`** (varsayılan açık): günde bir kez bağlı her hesapta alınmamış ödül aranır. Oyun hesabı bağlı olmayan ödül için tek bildirim gelir; ödül *Oyun hesabı bağlı değil* bölümünde bekler ve bağladığınızda alınır.
- **Kanal Puanları:** İzlenecek drop yokken takip ettiğiniz canlı kanallar puan için izlenir. `twitch_watch_streaks` yeni başlayan yayınları kısa süre izler, `twitch_follow_raids` baskınlara katılır, `twitch_second_channel` (varsayılan kapalı) yalnızca puan için bir kanal daha izler.
- **Ödül Kodları:** `twitch_collect_codes` Twitch bildirimlerinizdeki kodları *Envanter → Kodlar* sekmesine alır. Alınan SOOP ödüllerinin kodları da oradadır (`data/reward_codes.json`; cihazınızda düz metin olarak durur).
- **Uyku Saati:** `sleep_enabled`, `sleep_start`, `sleep_end`, `timezone`. Bu aralıkta elle başlattığınız hesap çalışmaya devam eder.
- **Bildirimler:** Masaüstü, Discord, Telegram, ntfy ve JSON webhook (`event`, `title`, `message`, …) ile `daily_summary`.
- **Telegram Botu:** **Ayarlar → Bildirimler → Telegram botu** bölümüne [@BotFather](https://t.me/BotFather)'dan aldığınız belirteci yapıştırın, **Sohbetimi bağla** düğmesine basın ve Telegram'da **Başlat**'a dokunun. Kod bir kez kullanılır ve 10 dakika geçerlidir.
  - Komutlar: `/durum`, `/siradakiler`, `/oduller`, `/puanlar`, `/oyunlar`, `/ekle <oyun>`, `/cikar <oyun>`, `/baslat`, `/durdur`, `/tara`, `/denetim` (yalnızca botun sahibi), `/yardim`. İngilizce adları da çalışır (`/status`, `/next`, …).
  - `telegram_commands` (varsayılan kapalı, sohbet bağlanınca açılır) o özel sohbetten ve izinli kullanıcılardan komut kabul eder. Gruplara ve kanallara bildirim gider, oralardan komut alınmaz.
  - **İzinli kullanıcılar** (`telegram_allowed_users`): başka hiç kimseye yanıt verilmez. İzni olmayan biri bota yazınca panelde *İzin bekleyenler* bölümünde görünür; oradan izin verebilir veya yok sayabilirsiniz. Sayısal kullanıcı kimliğini elle de yazabilirsiniz; `@kullanıcı adı` başkasına geçebildiği için kabul edilmez. İzinli kişi, uzaktan panel adresini görmek dışında bütün komutları kullanabilir; listeden çıkarınca izni hemen biter.
  - Çalışan her kopya için ayrı bot kullanın; Telegram bir botu aynı anda tek programın dinlemesine izin verir. 5 dakikadan eski komutlar çalıştırılmaz.
  - Uzaktan erişim açıkken bot panel adresini size gönderir. `/panel` adresi yeniden gösterir, yeniler ve yalnızca bu programın tünelini yeniden başlatır (cihazdaki başka tünellere dokunmaz).
  - **Mini uygulama:** Tünel açıkken yazı alanının yanındaki *Panel* düğmesi bütün paneli Telegram'ın içinde şifresiz açar. Açan kişiyi Telegram imzalar; yalnızca botun sahibi girebilir, izinli kullanıcılar giremez. Telefon ve bilgisayardaki Telegram uygulamalarında çalışır, tarayıcıdaki Telegram Web'de çalışmaz.
  - **Gruplar:** Bot gruplarda ve kanallarda çalışmaz, eklendiği anda ayrılır; bildirim için seçtiğiniz grup bunun dışındadır. Hiç eklenememesi için @BotFather'a `/setjoingroups` yazıp *Disable* seçin.
  - `/izleme` yayın izlemeyi kapatıp açar. Kapalıyken (`watching_enabled`) program yeniden başlasa da yalnızca bot ve panel çalışır.
- **Hata Denetimi:** *Ayarlar → Sistem → Hata denetimi* veri klasörünü, diski, bellek sınırını, interneti, saati, Telegram botunu, tünelin adresini, Steam anahtarını, günlüğü ve her hesabı (oturum, kendi proxy ya da VPN'i, izleme, bekleyen ödüller) dener. Sorunlar en üstte çıkar. Aynı denetim Telegram'da `/denetim` ile ve `python main.py --check` ile de yapılır; komut çalışan programa sorar ve `0` (sorun yok), `1` (hata var) ya da `2` (programa ulaşılamadı) koduyla biter. Ayar değiştirmez, izlemeyi durdurmaz.
- **Panelin İçinde Giriş Penceresi:** Paneli başka bir cihazdan açtığınızda ya da program ekransız çalıştığında *Giriş penceresi aç*, sitenin gerçek giriş sayfasını panelin içinde gösterir. Sayfa, programın çalıştığı cihazdaki geçici bir tarayıcıda açılır; girişi siz yaparsınız, sonra tarayıcı ve profili silinir. Şifre saklanmaz ve günlüğe yazılmaz. Cihazda Chromium, Chrome, Edge ya da Brave gerekir (Raspberry Pi / Debian: `sudo apt install chromium xvfb`; 512 MB servis sınırıyla ölçüldü). Twitch bunun yerine kodla giriş kullanır.
- **Uzaktan Erişim (Cloudflare Tunnel):** `cloudflared` programını kurun (Windows: `winget install --id Cloudflare.cloudflared`), sonra **Ayarlar → Sistem → Uzaktan erişim** bölümünde panel şifresi belirleyip **Paneli internetten aç** ayarını açın.
  - `remote_access` (varsayılan kapalı) panel şifresi veya OIDC olmadan açılmaz. Şifrenin yalnızca tuzlanmış scrypt özeti `data/.panel_password` dosyasında tutulur. `SDM_HOST` ile ağa açılmadıysa aynı bilgisayardaki pencerede sorulmaz. `.env` içindeki `SDM_WEB_PASSWORD` önceliklidir ve her yerde sorulur.
  - Belirteç girmezseniz hızlı tünel açılır: her açılışta değişen rastgele bir `https://….trycloudflare.com` adresi. Cloudflare bunu deneme amacıyla sunar, kesintisiz çalışma güvencesi vermez.
  - `tunnel_token` kendi alan adınızda sabit adres sağlar. Cloudflare panelinde bir tünel oluşturun, hizmet adresi `http://localhost:8766` (`tunnel_port`) olan bir alan adı ekleyin ve belirtecini yapıştırın. Belirteç `cloudflared`'a komut satırıyla değil ortam değişkeniyle verilir.
  - 15 dakikada 5 yanlış şifreden sonra o adres bekletilir; uzaktan yapılan bütün denemeler toplamda 60 ile sınırlıdır. Şifre değişince uzaktaki bütün oturumlar kapanır.
  - Docker kalıbında `cloudflared` yoktur. Kendi `cloudflared` kapsayıcınızı panel portuna yönlendirin; Cloudflare üzerinden gelen isteklere her durumda şifre sorulur.
- **Kick Günlük Ödülü:** `kick_daily_reward` (deneysel, varsayılan kapalı). Kick bunu otomatikleştiren hesapları yasaklayabilir.
- **Panele OIDC ile Giriş:** `SDM_OIDC_ISSUER`, `SDM_OIDC_CLIENT_ID`, `SDM_OIDC_CLIENT_SECRET` ve `SDM_OIDC_ALLOWED` değerlerini girin. Dönüş adresi olarak `<panel adresi>/api/panel-auth/oidc/callback` kaydedin. Ters vekil arkasında `SDM_PUBLIC_URL` da gerekir. Yalnızca izin listesindeki doğrulanmış e-posta ya da `sub` değerleri girebilir.
- **Veri Kullanımı:** `data_mode`, `zero` (varsayılan, yalnızca izleme sinyali) veya `lowest` (yayın en düşük kalitede HLS ile indirilir, saklanmaz) olur. `platform_data_modes` bunu platform başına değiştirir, örneğin `{"kick": "lowest"}`; ek hesaplar platformlarının seçimini kullanır.
  - Herkese açık yayınlarda ölçülen: CHZZK 144p saatte yaklaşık 55 MB, Kick 160p 100 MB, Twitch 160p 125 MB, SOOP 125 MB, VK Video 240p 265 MB. Bilibili (girişsiz) ve bazı Steam yayınları tek kalite sunar; saatte 0,8–1,8 GB harcayabilir.
  - İzleme sinyali iki seçimde de sürer. Video alınamazsa program sinyale devam eder, bunu Ana Sayfa'da gösterir ve yeniden dener. Twitch'teki isteğe bağlı ikinci kanalın videosu hiç indirilmez.
  - YouTube, Douyu ve Facebook kullanılabilir bir HLS adresi vermez; onlarda her zaman yalnızca sinyal gönderilir.
- **Kanala Özel Ödüller (Twitch):** `twitch_drop_scope`; `streamers_first` (varsayılan), `all`, `streamers_only` veya `general_only`.
  - `streamers_first`, kanala özel kampanyanın kanallarından biri yayına girince onu izler; genel kampanyalar her zaman izlenebilir. Oyun listeniz, elle verdiğiniz sıra ve elle seçtiğiniz kampanya yine önce gelir. `all` iki türü bitiş tarihine göre karışık sıralar.
  - Listedeki bütün kanallara bakılır (istek başına 100 kanal). Yalnızca kampanyanın oyununu yayınlayan canlı kanal sayılır.
  - Twitch kanala özel kampanyayı yalnızca yayıncı canlıyken bildirir. Program bildiklerini bitene kadar `data/campaign_memory.json` dosyasında tutar, yeniden başlatınca kaybolmaz. Program tarama yaparken yayıncısı hiç canlı olmamış kampanya görülemez.
  - Kampanyadaki *kanal* düğmesi şu an canlı olanları listeler; *İzle* ile tek bir kanalı sabitleyebilirsiniz.
- **Kick Drop Kapsamı:** `all`, `streamers_first` (önce yayıncı drop'ları, hepsi çevrimdışıysa genel), `streamers_only` veya `general_only`.
- **Twitch Doğrulama & Kanal Puanı:** İsteğe bağlı `available_drops_check` (`DropsHighlightService_AvailableDrops`) ve `auto_claim_channel_points` (bonus puan sandıklarını otomatik toplar).
- **Abonelik Ödülü Hatırlatmaları:** Tekrar bildirim yapmaması için `data/sub_rewards_state.json` içinde saklanır; öncelikli oyunlar, izlenen oyun, aktif drop oyunları ve kazanılmış ödül geçmişiyle eşleştirilir.
- **Özel İzleme Kuyruğu:** `data/queue.json` içinde saklanır. `target_minutes` (`0` = sınırsız). Çevrimdışı öğeler `TEKRAR` durumuna alınır (3 dk sonra yeniden denenir).
- **Kick Tarayıcı Lite Kontrolleri:** Gömülü tarayıcı videoyu her zaman engeller; `lowest` seçiliyse videoyu program HLS ile kendisi indirir. Seçenekler: `enforce_mute`, `hide_player`, `mini_player` (400×225 her zaman üstte) ve `persistent_profile` (`data/browser_profile/kick`).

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
- `SDM_HEADLESS`, `SDM_DESKTOP`, `SDM_START_TRAY`, `SDM_AUTO_START`, `SDM_WATCHING`, `SDM_BROWSER`, `SDM_ALLOW_MULTIPLE`
- `SDM_PRIORITY_MODE`, `SDM_ONLY_LISTED_GAMES`, `SDM_ONLY_LINKED_REWARDS`, `SDM_PRIORITY_GAMES`, `SDM_EXCLUDED_GAMES`, `SDM_BROADCASTER_LANGUAGES`
- `SDM_TWITCH_DROP_SCOPE`, `SDM_KICK_DROP_SCOPE`, `SDM_AUTO_CLAIM`, `SDM_AUTO_CLAIM_POINTS`, `SDM_PREEMPT_HIGHER_PRIORITY`, `SDM_AVAILABLE_DROPS_CHECK`, `SDM_REALTIME_UPDATES`
- `SDM_DATA_MODE` (`zero|lowest`), `SDM_PLATFORM_DATA_MODES` (`twitch=lowest,kick=zero`), `SDM_REMIND_SUB_REWARDS`, `SDM_PROXY_URL`, `SDM_DISCORD_WEBHOOK`, `SDM_TELEGRAM_BOT_TOKEN`, `SDM_TELEGRAM_CHAT_ID`, `SDM_TELEGRAM_COMMANDS`, `SDM_TELEGRAM_ALLOWED_USERS` (`123456789=Ali,987654321`), `SDM_REMOTE_ACCESS`, `SDM_TUNNEL_TOKEN`, `SDM_TUNNEL_PORT`, `SDM_CLOUDFLARED`, `SDM_NTFY_URL`, `SDM_NTFY_TOKEN`, `SDM_JSON_WEBHOOK`, `SDM_TIMEZONE`
- `SDM_OIDC_ISSUER`, `SDM_OIDC_CLIENT_ID`, `SDM_OIDC_CLIENT_SECRET`, `SDM_OIDC_ALLOWED`, `SDM_PUBLIC_URL`
- `SDM_LANGUAGE` (`tr|en|fr|de|es|ru|pl|pt`), `SDM_THEME` (`dark|light`), `SDM_LOG_LEVEL`, `SDM_LOG_TO_FILE`
- Takip listeleri: `SDM_STEAM_WATCH_IDS`, `SDM_SOOP_WATCH_CHANNELS`, `SDM_YOUTUBE_WATCH_CHANNELS`, `SDM_VKVIDEO_WATCH_CHANNELS`, `SDM_BILIBILI_WATCH_ROOMS`, `SDM_DOUYU_WATCH_ROOMS`, `SDM_FACEBOOK_WATCH_CHANNELS`
