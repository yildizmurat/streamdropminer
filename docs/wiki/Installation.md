# Installation / Kurulum

[🇬🇧 English](#english) | [🇹🇷 Türkçe](#turkce)

---

<a id="english"></a>
## 🇬🇧 English

### 1. Pre-built Releases (Recommended)
Download from [GitHub Releases](https://github.com/yildizmurat/streamdropminer/releases):
- **Windows x64:** `streamdropminer-vX.Y.Z-windows-x64.zip` → extract and run `streamdropminer.exe`. Keep `streamdropminer.exe` together with `_internal/` in the same folder.
- **Linux Desktop x64:** `streamdropminer-vX.Y.Z-linux-desktop-x64.tar.gz` → extract and run `./streamdropminer --desktop`.
- **Linux Headless / Raspberry Pi:** `linux-headless-x64.tar.gz` or `linux-headless-arm64.tar.gz` → extract, copy `.env.example` to `.env`, set `SDM_WEB_PASSWORD`, and run `./streamdropminer --headless`.
- **Android:** Install `streamdropminer-vX.Y.Z-android-debug.apk`, or open `http://<ip>:8765` in Android Chrome → *Add to Home screen* (PWA), or run `./deploy/install-termux.sh` inside Termux.
- **Browser Extension:**
  - Chrome / Edge / Brave: unzip `chrome-extension.zip`, open `chrome://extensions`, enable *Developer mode*, click *Load unpacked*.
  - Firefox: open `about:debugging#/runtime/this-firefox` → *Load Temporary Add-on* → select `firefox-extension.xpi` (or `manifest.json` from unpacked folder).

### 2. Run from Source (Python 3.10+)
```bash
# Desktop (PyQt6-WebEngine + tray)
pip install -r requirements-desktop.txt
python main.py --desktop

# Headless (Raspberry Pi / server, ~60-90 MB RAM)
pip install -r requirements-core.txt
python main.py --headless
```
Optional: `pip install browser-cookie3` to import cookies directly from installed Chrome/Edge/Firefox/Brave.

### 3. Linux `systemd` & Docker
```bash
# systemd (headless)
chmod +x deploy/install-linux.sh
./deploy/install-linux.sh --headless --systemd
nano .env
sudo systemctl restart streamdropminer

# Docker Compose (x86_64 & ARM64)
cp .env.example .env
nano .env
docker compose up -d --build
```

### 4. Build Executables Yourself
```bash
python build/build_desktop.py             # Output: dist/streamdropminer/streamdropminer(.exe)
python build/build_desktop.py --headless  # Headless binary without PyQt6
python extension/build_extension.py       # Output: extension/dist/
```

---

<a id="turkce"></a>
## 🇹🇷 Türkçe

### 1. Hazır Sürümler (Önerilen)
[GitHub Releases](https://github.com/yildizmurat/streamdropminer/releases) sayfasından indirin:
- **Windows x64:** `streamdropminer-vX.Y.Z-windows-x64.zip` → çıkarın ve `streamdropminer.exe` dosyasını çalıştırın. `streamdropminer.exe` ile `_internal/` klasörünü her zaman aynı dizinde tutun.
- **Linux Masaüstü x64:** `streamdropminer-vX.Y.Z-linux-desktop-x64.tar.gz` → çıkarıp `./streamdropminer --desktop` çalıştırın.
- **Linux Ekransız / Raspberry Pi:** `linux-headless-x64.tar.gz` veya `linux-headless-arm64.tar.gz` → çıkarın, `.env.example` dosyasını `.env` olarak kopyalayın, `SDM_WEB_PASSWORD` belirleyin ve `./streamdropminer --headless` çalıştırın.
- **Android:** `streamdropminer-vX.Y.Z-android-debug.apk` kurun veya Android Chrome'da `http://<ip>:8765` → *Ana ekrana ekle* (PWA) yapın ya da Termux içinde `./deploy/install-termux.sh` çalıştırın.
- **Tarayıcı Eklentisi:**
  - Chrome / Edge / Brave: `chrome-extension.zip` dosyasını açın, `chrome://extensions` → *Geliştirici modu* → *Paketlenmemiş öğe yükle*.
  - Firefox: `about:debugging#/runtime/this-firefox` → *Geçici Eklenti Yükle* → `firefox-extension.xpi` (veya açılmış klasörden `manifest.json`).

### 2. Kaynak Koddan Çalıştırma (Python 3.10+)
```bash
# Masaüstü (PyQt6-WebEngine + sistem tepsisi)
pip install -r requirements-desktop.txt
python main.py --desktop

# Ekransız (Raspberry Pi / sunucu, ~60-90 MB RAM)
pip install -r requirements-core.txt
python main.py --headless
```
İsteğe bağlı: Kurulu Chrome/Edge/Firefox/Brave'den çerez okumak için `pip install browser-cookie3`.

### 3. Linux `systemd` ve Docker
```bash
# systemd (ekransız)
chmod +x deploy/install-linux.sh
./deploy/install-linux.sh --headless --systemd
nano .env
sudo systemctl restart streamdropminer

# Docker Compose (x86_64 ve ARM64)
cp .env.example .env
nano .env
docker compose up -d --build
```

### 4. Kendi `.exe` / İkili Dosyanızı Derleme
```bash
python build/build_desktop.py             # Çıktı: dist/streamdropminer/streamdropminer(.exe)
python build/build_desktop.py --headless  # PyQt6 olmadan ekransız sürüm
python extension/build_extension.py       # Çıktı: extension/dist/
```
