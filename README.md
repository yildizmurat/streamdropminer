# StreamDropMiner

Twitch, Kick, CHZZK, SOOP, Steam Yayın ve YouTube Gaming üzerindeki oyun ödüllerini (Drops) **video indirmeden**, arka planda ve **ultra düşük internet kotasıyla** takip edip toplayan çoklu platform madencisi.

Windows masaüstü uygulaması, Linux uygulaması, Raspberry Pi / ekransız sunucu (`.env` + `systemd` + Docker), Chrome/Firefox eklentisi, Android uygulaması (Kotlin/Jetpack Compose + PWA + Termux) ve canlı web kontrol paneli içerir.

Mimari olarak [TwitchDropsMiner](https://github.com/DevilXD/TwitchDropsMiner) (MIT), [KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner), [StreamDropCollector](https://github.com/tsgsOFFICIAL/StreamDropCollector) (MIT) ve [chzzk-drop-keeper](https://github.com/cm745633/chzzk-drop-keeper) (MIT) projelerinden esinlenilerek yazılmıştır.

---

## Desteklenen Platformlar

| Platform | Destek Seviyesi | Düşük Kota Yöntemi | Otomatik Ödül Alma |
| :--- | :--- | :--- | :--- |
| **Twitch** | Tam Destek | En düşük kalite HLS `.m3u8` + `.ts` **HTTP `HEAD`** (+ opsiyonel Spade GQL) | Evet |
| **Kick** | Tam Destek | Viewer WebSocket + HLS `HEAD` (yedek: sessiz `PyQt6-WebEngine` Tarayıcı Lite) | Evet |
| **CHZZK (Naver)** | Tam Destek | Halka açık kampanya keşfi + HLS `HEAD` | Evet |
| **SOOP** *(eski AfreecaTV)* | Canlı `[Drops]` | `is_drops=1` canlı yayın keşfi + düşük boyutlu yoklama | SOOP Envanteri'nden |
| **Steam Yayın** | Takip Listesi + Trend | `getbroadcastmpd` + `heartbeat` + HLS `HEAD` | Otomatik (envantere düşer) |
| **YouTube Gaming** | Takip Listesi | `api/stats/playback` + `watchtime` + HLS `HEAD` | Otomatik (bağlı hesaba) |

> **Neden Trovo / TikTok / Discord Quests yok?** Trovo şu an erişilemiyor/kapanmış durumda; TikTok LIVE sıkı imzalı mobil API gerektiriyor; Discord Quests ise kullanıcı token'ıyla self-bot otomasyonunda yüksek hesap kapatma (ban) riski taşıyor. `dropminer/providers/base.py` içindeki `PlatformProvider` arayüzüyle dilediğiniz başka bir platformu kolayca ekleyebilirsiniz.

---

## 1. Windows & Linux Masaüstü Uygulaması

```bash
pip install -r requirements-desktop.txt
```

- **Windows:**
  - `start_desktop.bat` → Yerel masaüstü penceresi (kapatınca sistem tepsisine küçülür).
  - `start.bat` → Sistem tepsisi + varsayılan tarayıcıda panel.
  - `start_background.vbs` → Konsol penceresi olmadan doğrudan sistem tepsisinde.
  - `.exe` paketlemek için: `python build/build_desktop.py`
- **Linux (Ubuntu / Debian / Arch vb.):**
  - Otomatik kurulum + uygulama menüsü kısayolu: `./deploy/install-linux.sh --desktop`
  - Çalıştırma: `./start.sh --desktop`

---

## 2. Raspberry Pi / Ekransız Linux Sunucu (`.env` + Uzaktan Web Paneli)

Ekransız cihazlarda ağır `PyQt6` paketleri kurulmaz (`requirements-core.txt` yeterlidir, ~60–90 MB RAM).

### Yöntem A — Tek Komutla Kurulum (`systemd`)
```bash
chmod +x deploy/install-linux.sh
./deploy/install-linux.sh --headless --systemd
nano .env   # SDM_PORT ve mutlaka SDM_WEB_PASSWORD ayarlayın!
sudo systemctl restart streamdropminer
```

### Yöntem B — Docker / Docker Compose (ARM64 & x86_64)
```bash
cp .env.example .env
nano .env
docker compose up -d --build
```

### `.env` Ayarları (Özet)
Tüm seçenekler `.env.example` içindedir:
- `SDM_HOST=0.0.0.0` (yerel ağdan/uzaktan erişim için) ve `SDM_PORT=8765` (istediğiniz port).
- `SDM_WEB_PASSWORD=...` — `0.0.0.0` ile ağa açarken **mutlaka** belirleyin. Web panelinde şifreli giriş ekranı açılır; eklenti ve Android uygulaması `X-API-Key` ile bağlanır.
- `SDM_HEADLESS=true`, `SDM_AUTO_START=true`.
- İsterseniz platform token'larını `.env`'ye yazın (`SDM_TWITCH_TOKEN`, `SDM_KICK_TOKEN`, `SDM_CHZZK_NID_AUT`, `SDM_CHZZK_NID_SES`, `SDM_STEAM_LOGIN_SECURE`, `SDM_SOOP_COOKIES`, `SDM_YOUTUBE_COOKIES`) — **veya** hiç yazmadan tarayıcı eklentisi / Android uygulamasıyla tek tıkla Raspberry Pi'ye gönderin.

> İnternet üzerinden ev dışından bağlanmak isterseniz port yönlendirmek yerine **Tailscale** veya **WireGuard** VPN kullanmanız önerilir.

---

## 3. Tarayıcı Eklentisi (Chrome / Edge / Brave / Firefox)

`extension/` klasöründedir. Paketleri üretmek için:

```bash
python extension/build_extension.py
```

- **Chrome / Edge / Brave:** `chrome://extensions` → **Geliştirici modu** → **Paketlenmemiş öğe yükle** → `extension/dist/chrome` klasörünü seçin (veya `extension/dist/streamdropminer-chrome.zip`).
- **Firefox:** `about:debugging#/runtime/this-firefox` → **Geçici Eklenti Yükle** → `extension/dist/firefox/manifest.json` (veya imzalı/Developer Edition için `extension/dist/streamdropminer-firefox.xpi`).

**Ne yapar?**
- Açık olduğunuz sitedeki (Twitch, Kick, CHZZK, SOOP, Steam, YouTube) oturumu **tek tıkla** PC veya Raspberry Pi'deki `StreamDropMiner` sunucunuza aktarır.
- Açık kanalı sunucuya "Bu Kanalı İzlet" diye sabitler.
- Araç çubuğu rozetinde aktif izleme/hazır ödül sayısını gösterir.
- Sunucusuz modda: Drops envanter sayfalarında ödülleri otomatik tıklar ve isteğe bağlı olarak yayın sekmelerini sessiz/160p tercihine alır.

---

## 4. Android Kullanımı (3 Seçenek)

1. **Yerel Android Uygulaması (`android/`):** Kotlin + Jetpack Compose (Material 3) ile yazılmıştır. Sunucu kontrolü, uygulama içi `WebView` ile 6 platforma giriş yapıp Raspberry Pi'ye tek tıkla aktarım ve `WorkManager` ile arka plan drop bildirimleri içerir. Ayrıntılar için `android/README.md` (Android Studio veya `.github/workflows/build-android.yml` ile APK derleme).
2. **Anında PWA Kurulumu:** APK derlemeden Android Chrome'da `http://<IP>:8765` adresini açıp **Menü → Ana ekrana ekle** deyin.
3. **PC/Pi Olmadan Doğrudan Telefonda (Termux):** `./deploy/install-termux.sh`

---

## Güvenlik ve Uyarı

- Oturum bilgileriniz hiçbir üçüncü taraf sunucuya gönderilmez; yalnızca yerel `data/sessions.dat` dosyasında saklanır (Windows'ta **DPAPI** ile şifreli).
- Uygulama şifrenizi saklamaz ve 2FA, CAPTCHA veya Cloudflare gibi güvenlik kontrollerini otomatik aşmaya çalışmaz; giriş yaparken bu adımları normal tarayıcıda siz tamamlarsınız.
- Twitch/Kick/CHZZK/SOOP/Steam/YouTube için resmi olmayan web/GQL uç noktaları kullanılır. Platformlar uç noktaları değiştirebilir veya otomatik istemcileri kısıtlayabilir — yalnızca kendi kişisel hesabınızda, sorumluluk size ait olmak üzere kullanın.
