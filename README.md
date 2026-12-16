# streamdropminer

Twitch, Kick, CHZZK, SOOP, Steam Yayın ve YouTube Gaming üzerindeki oyun ödüllerini (Drops) **video indirmeden**, arka planda ve **ultra düşük internet kotasıyla** takip edip toplayan çoklu platform madencisi.

Windows masaüstü uygulaması, Linux uygulaması, Raspberry Pi / ekransız sunucu (`.env` + `systemd` + Docker), Chrome/Firefox eklentisi, Android uygulaması (Kotlin/Jetpack Compose + PWA + Termux) ve canlı web kontrol paneli içerir.

Mimari olarak [TwitchDropsMiner](https://github.com/DevilXD/TwitchDropsMiner) (MIT), [kickautodrops](https://github.com/PBA4EVSKY/kickautodrops) (MIT), [KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner), [StreamDropCollector](https://github.com/tsgsOFFICIAL/StreamDropCollector) (MIT) ve [chzzk-drop-keeper](https://github.com/cm745633/chzzk-drop-keeper) (MIT) projelerinden esinlenilerek özgün olarak yazılmıştır.

---

## Öne Çıkan Özellikler (v1.1)

- **Abonelik / Hediye Abonelik Ödülü Hatırlatıcısı:** Twitch (*Support a Streamer* / `fetchRewardCampaigns`), Kick (izleme dışı abonelik/hediye kuralları) ve CHZZK (süre dışı ödül koşulları) üzerindeki ücretli kampanyaları otomatik tespit eder; boşa izlemek yerine **öncelikli, izlediğiniz, aktif drop'u olan veya ödül aldığınız oyunlarda** çıktığında web paneli banner'ı, masaüstü tepsi bildirimi, Discord webhook, Telegram bot ve tarayıcı eklentisi rozetiyle hatırlatır.
- **TwitchDropsMiner'dan gelen özellikler:** Sıfır video HLS `HEAD`, 3 öncelik modu (`ending_soonest`, `lowest_availability`, `priority_only`), `AvailableDrops` yayın doğrulaması, daha yüksek öncelikli kampanya açılınca otomatik geçiş (+ çevrimiçi bekleme süresi), yaklaşan kampanya başlangıç zamanlayıcısı, takip edilen canlı kanallar tablosu, yayıncı dili filtresi, Twitch bonus kanal puanı otomatik toplama, HTTP/SOCKS proxy, işletim sistemi başlangıcına ekleme (Windows `HKCU\...\Run` / Linux XDG autostart), `--tray` / `--log` / `--version` CLI bayrakları, tek-örnek kilidi (`data/lock.file`), durum renkli sistem tepsisi ikonu, gizli verilerden arındırılmış hata ayıklama JSON dışa aktarımı ve aynı Twitch hesabıyla izleme uyarısı.
- **KickDropsMiner'dan gelen özellikler:** Hedef dakikalı (`0` = sınırsız) özel izleme kuyruğu (çevrimdışıysa `TEKRAR` etiketiyle atlayıp sonra geri dönme, yalnızca canlıyken süre işleme, duraklat/devam/durdur/sıfırla/sırala), kampanya katılımcı kanal önizleme modalı (avatarlarla tekli veya **Tümünü Kuyruğa Ekle**), isteğe bağlı `browser-cookie3` ile Chrome/Edge/Firefox/Brave'den çerez alma, Kick Tarayıcı Lite için zorunlu sessize alma / `<video>` gizleme / her zaman üstte mini oynatıcı / kalıcı profil (`data/browser_profile/kick`), açık/koyu tema ve çoklu dil arayüzü (TR, EN, FR, DE, ES, RU, PL, PT).
- **kickautodrops'tan gelen özellikler:** Netscape `cookies.txt` (*Get cookies.txt LOCALLY*) ve JSON çerez içe aktarma (yapıştır veya dosya seç — 6 platformun tamamı için), Kick drop kapsamı (`all`, `streamers_first` = önce yayıncı drop'ları, çevrimdışıysa genel, `streamers_only`, `general_only`), izlenen yayıncı başka oyuna geçince otomatik kanal değiştirme ve isteğe bağlı Telegram Bot bildirimleri.

> **Kasıtlı olarak eklenmeyenler:** Anti-bot / Cloudflare atlatma araçları (`undetected-chromedriver`, `curl_cffi` TLS parmak izi taklidi, CAPTCHA çözücüler) ve `PyQt6-WebEngine` tarafından yerel olarak desteklenmeyen Chrome `.crx` eklenti yüklemesi eklenmemiştir. Güvenlik doğrulaması çıkarsa kullanıcı bunu normal tarayıcı penceresinde tamamlar.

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
- Açık olduğunuz sitedeki (Twitch, Kick, CHZZK, SOOP, Steam, YouTube) oturumu **tek tıkla** PC veya Raspberry Pi'deki `streamdropminer` sunucunuza aktarır.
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
