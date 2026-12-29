---
tags: [kurulum, yapilandirma]
updated: 2026-12-29
---

# Ortam Değişkenleri (`.env`) ve CLI

← [[00 - Ana Sayfa (MOC)]] · [[Kurulum]]

## CLI Bayrakları (`main.py`)
| Bayrak | Açıklama |
| :--- | :--- |
| `--version` | Sürümü yazdırır ve çıkar |
| `--env-file YOL` | Özel `.env` dosya yolu |
| `--host IP` | Dinlenecek IP (`127.0.0.1` yerel, `0.0.0.0` ağ/uzak) |
| `--port PORT` | Port numarası (varsayılan `8765`) |
| `--headless` | Yalnızca sunucu (GUI/tepsi yok) |
| `--desktop` | PyQt6-WebEngine masaüstü penceresini aç |
| `--tray` | Sistem tepsisinde küçültülmüş başlat |
| `--log` | `data/streamdropminer.log` dosyasına yaz (5 MB rotasyon) |
| `--check` | Çalışan programda [[Hata Denetimi]] yapar; çıkış kodu `0` sorun yok, `1` hata var, `2` programa ulaşılamadı |
| `--allow-multiple` | `data/lock.file` tek-örnek kilidini atla |
| `--no-browser` | Açılışta tarayıcıyı açma |
| `--no-tray` | Sistem tepsisi ikonunu kapat |

## Önemli `.env` Değişkenleri
- **Sunucu & Güvenlik:** `SDM_HOST`, `SDM_PORT`, `SDM_DATA_DIR`, `SDM_WEB_PASSWORD`, `SDM_SESSION_SECRET`, `SDM_REMOTE_ACCESS`, `SDM_TUNNEL_TOKEN`, `SDM_TUNNEL_PORT`, `SDM_CLOUDFLARED`
- **Mod:** `SDM_HEADLESS`, `SDM_DESKTOP`, `SDM_START_TRAY`, `SDM_AUTO_START`, `SDM_WATCHING`, `SDM_BROWSER`, `SDM_ALLOW_MULTIPLE`, `SDM_ENV_OVERRIDE_SESSIONS`
- **Madencilik:** `SDM_PRIORITY_MODE`, `SDM_ONLY_LISTED_GAMES`, `SDM_ONLY_LINKED_REWARDS`, `SDM_PRIORITY_GAMES`, `SDM_EXCLUDED_GAMES`, `SDM_SIMULTANEOUS_MINING`, `SDM_AUTO_CLAIM`, `SDM_AUTO_CLAIM_POINTS`, `SDM_PREEMPT_HIGHER_PRIORITY`, `SDM_AVAILABLE_DROPS_CHECK`, `SDM_REALTIME_UPDATES`, `SDM_BROADCASTER_LANGUAGES`, `SDM_TWITCH_DROP_SCOPE`, `SDM_KICK_DROP_SCOPE`
- **Veri kullanımı:** `SDM_DATA_MODE` (`zero|lowest`), `SDM_PLATFORM_DATA_MODES` (`twitch=lowest,kick=zero`)
- **Hatırlatma & Bildirim:** `SDM_REMIND_SUB_REWARDS`, `SDM_DISCORD_WEBHOOK`, `SDM_TELEGRAM_BOT_TOKEN`, `SDM_TELEGRAM_CHAT_ID`, `SDM_TELEGRAM_COMMANDS`, `SDM_TELEGRAM_ALLOWED_USERS`, `SDM_NTFY_URL`, `SDM_NTFY_TOKEN`, `SDM_JSON_WEBHOOK`, `SDM_TIMEZONE`
- **Panele OIDC girişi:** `SDM_OIDC_ISSUER`, `SDM_OIDC_CLIENT_ID`, `SDM_OIDC_CLIENT_SECRET`, `SDM_OIDC_ALLOWED`, `SDM_PUBLIC_URL`
- **Steam kitaplığı:** `SDM_STEAM_PROFILE`, `SDM_STEAM_API_KEY` ([[Steam Profilinden Oyun Okuma]])
- **Ağ & Arayüz:** `SDM_PROXY_URL`, `SDM_WIREPROXY` ([[Hesap Başına Proxy ve VPN]]), `SDM_LANGUAGE` (`tr|en|fr|de|es|ru|pl|pt`), `SDM_THEME` (`dark|light`), `SDM_LOG_LEVEL`, `SDM_LOG_TO_FILE`
- **Takip Listeleri:** `SDM_STEAM_WATCH_IDS`, `SDM_SOOP_WATCH_CHANNELS`, `SDM_YOUTUBE_WATCH_CHANNELS`, `SDM_VKVIDEO_WATCH_CHANNELS`, `SDM_BILIBILI_WATCH_ROOMS`, `SDM_DOUYU_WATCH_ROOMS`, `SDM_FACEBOOK_WATCH_CHANNELS`
- **Oturum Tohumları:** `SDM_TWITCH_TOKEN`, `SDM_KICK_TOKEN`, `SDM_KICK_COOKIES`, `SDM_CHZZK_NID_AUT`, `SDM_CHZZK_NID_SES`, `SDM_STEAM_LOGIN_SECURE`, `SDM_STEAM_SESSIONID`, `SDM_SOOP_COOKIES`, `SDM_YOUTUBE_COOKIES`, `SDM_VKVIDEO_COOKIES`, `SDM_VKVIDEO_TOKEN`, `SDM_BILIBILI_SESSDATA`, `SDM_BILIBILI_BILI_JCT`, `SDM_DOUYU_COOKIES`, `SDM_FACEBOOK_C_USER`, `SDM_FACEBOOK_XS`

> [!warning] Uzaktan Erişim Güvenliği
> `SDM_HOST=0.0.0.0` ayarlandığında mutlaka güçlü bir `SDM_WEB_PASSWORD` belirleyin.
