---
tags: [kurulum, streamdropminer]
updated: 2026-12-29
---

# Kurulum

← [[00 - Ana Sayfa (MOC)]]

## Hazır Sürümler (GitHub Releases)
Adres: https://github.com/yildizmurat/streamdropminer/releases (depo 2026-12-29'da yeniden oluşturuldu, henüz hazır paket yok; o zamana kadar kaynak koddan çalıştırın)

- **Windows x64:** `streamdropminer-vX.Y.Z-windows-x64.zip` dosyasını çıkarın ve `streamdropminer.exe` çalıştırın. `_internal/` klasörü `.exe` ile **aynı dizinde** kalmalıdır.
- **Linux Masaüstü x64:** `streamdropminer-vX.Y.Z-linux-desktop-x64.tar.gz` → `./streamdropminer --desktop`
- **Linux Ekransız / Raspberry Pi:** `linux-headless-x64.tar.gz` veya `linux-headless-arm64.tar.gz` → `./streamdropminer --headless`
- **Android:** `streamdropminer-vX.Y.Z-android-debug.apk` (veya Android Chrome'dan `http://<ip>:8765` → *Ana ekrana ekle* / PWA, ya da Termux: `./deploy/install-termux.sh`).
- **Tarayıcı Eklentisi:**
  - Chrome / Edge / Brave: `chrome-extension.zip` açın → `chrome://extensions` → Geliştirici modu → *Paketlenmemiş öğe yükle*.
  - Firefox: `about:debugging#/runtime/this-firefox` → *Geçici Eklenti Yükle* → `firefox-extension.xpi`.

## Kaynak Koddan Çalıştırma (Python 3.10+)
```bash
# Masaüstü (PyQt6-WebEngine + sistem tepsisi)
pip install -r requirements-desktop.txt
python main.py --desktop

# Ekransız (Raspberry Pi / VPS, ~60-90 MB RAM)
pip install -r requirements-core.txt
python main.py --headless
```

> [!tip] İsteğe bağlı tarayıcı çerez okuma
> `pip install browser-cookie3` kurulursa Hesaplar sekmesinden Chrome/Edge/Firefox/Brave çerezleri doğrudan alınabilir.

## Raspberry Pi
```bash
sudo ./deploy/install-raspberrypi.sh   # ayarlar dosyanın başında
```
Seçenekler ve bellek sınırı: [[Raspberry Pi Kurulum Dosyası]]

## Linux `systemd` ve Docker
```bash
# systemd
chmod +x deploy/install-linux.sh
./deploy/install-linux.sh --headless --systemd
nano .env
sudo systemctl restart streamdropminer

# Docker Compose
cp .env.example .env
nano .env
docker compose up -d --build
```

## Yerel Derleme
```bash
python build/build_desktop.py             # Masaüstü (.exe / PyQt6-WebEngine dahil)
python build/build_desktop.py --headless  # Hafif ekransız ikili dosya
python extension/build_extension.py       # Eklenti paketleri
```

İlgili: [[Ortam Değişkenleri (.env) ve CLI]] · [[Raspberry Pi Kurulum Dosyası]] · [[Raspberry Pi Uzaktan Yönetim]]
