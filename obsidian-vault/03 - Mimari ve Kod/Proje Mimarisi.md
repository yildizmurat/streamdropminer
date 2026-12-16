---
tags: [mimari, kod]
updated: 2026-12-17
---

# Proje Mimarisi

← [[00 - Ana Sayfa (MOC)]]

```mermaid
flowchart LR
  UI["Web Panel / PWA / Desktop (PyQt6)"] <-->|REST + WS| API["dropminer/web/server.py"]
  EXT["Chrome/Firefox Eklenti"] -->|HTTP + X-API-Key| API
  AND["Android Uygulaması"] -->|HTTP + X-API-Key| API
  API <--> ENG["dropminer/engine.py (MinerEngine)"]
  ENG <--> STO["storage.py (DPAPI / JSON)"]
  ENG --> NOT["notifications.py (Tepsi / Discord / Telegram)"]
  ENG --> BW["bandwidth.py"]
  ENG <--> PROV["providers/* (10 Platform)"]
  PROV --> HTTP["httpx + websockets"]
  PROV --> BWK["desktop/kick_browser_worker.py"]
```

## Ana Klasörler ve Dosyalar
- `main.py` — CLI giriş noktası, `--desktop` / `--headless` / `--tray`, `--_internal-login` / `--_internal-kick-worker`, tek-örnek kilidi.
- `dropminer/models.py` — Pydantic v2 veri modelleri (`AppConfig`, `DropCampaign`, `SubRewardReminder`, `QueueItem`, `LiveChannel`, `PlatformStatus` vb.).
- `dropminer/engine.py` — Eşzamanlı platform döngüleri, önceliklendirme, yüksek öncelikli geçiş, yaklaşan kampanya zamanlayıcı, kuyruk, abonelik ödülü eşleştirme, takip edilen kanallar.
- `dropminer/storage.py` — `data/config.json`, `data/sessions.dat` (Windows DPAPI şifreli / POSIX `0600`), `data/stats.json`, `data/claimed_history.json`, `data/queue.json`, `data/sub_rewards_state.json`, `data/streamdropminer.log`.
- `dropminer/cookies_io.py` — Netscape `cookies.txt` / JSON ayrıştırma ve isteğe bağlı `browser_cookie3` okuyucu.
- `dropminer/autostart.py` — Windows `HKCU\...\Run`, Linux `~/.config/autostart` ve `InstanceLock` (`data/lock.file`).
- `dropminer/providers/` — `base.py`, `registry.py` ve 10 platform sınıfı.
- `dropminer/web/` — `server.py`, `auth.py` (HMAC-SHA256), `static/{index.html,styles.css,app.js,i18n.js,sw.js,manifest.webmanifest}`.
- `dropminer/desktop/` — `desktop_app.py`, `tray.py` (durum renkli ikon), `login_window.py`, `kick_browser_worker.py`.
- `extension/` — Chrome + Firefox MV3 eşlikçi eklenti (`build_extension.py`).
- `android/` — Kotlin + Jetpack Compose + Material 3 eşlikçi uygulama.
- `build/build_desktop.py` — PyInstaller derleyici (`--onedir`, isteğe bağlı `--headless`).
- `.github/workflows/release.yml` — 8 işlik çoklu platform CI/CD release hattı.

İlgili: [[API Uç Noktaları]] · [[Özellikler ve Referanslar]]
