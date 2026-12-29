#!/usr/bin/env bash
# streamdropminer — Linux & Raspberry Pi OS (ARM64/ARMv7/x86_64) kurulum betiği
# Kullanım:
#   ./deploy/install-linux.sh --headless --systemd   (Raspberry Pi / sunucu)
#   ./deploy/install-linux.sh --desktop              (Ubuntu / Linux masaüstü)
#
# Raspberry Pi'de ayrı servis kullanıcısı ve seçeneklerle kurulum için: deploy/install-raspberrypi.sh
set -euo pipefail

# systemd servisinin kullanabileceği en çok bellek; değiştirip betiği yeniden çalıştırabilirsiniz
MEMORY_LIMIT="512M"

MODE="headless"
INSTALL_SYSTEMD="false"
for arg in "$@"; do
  case "$arg" in
    --headless) MODE="headless" ;;
    --desktop) MODE="desktop" ;;
    --systemd) INSTALL_SYSTEMD="true" ;;
    *) echo "Bilinmeyen parametre: $arg"; exit 1 ;;
  esac
done

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

echo "=== streamdropminer Kurulumu (mod: $MODE, dizin: $APP_DIR) ==="

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 bulunamadi. Ornek: sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
  exit 1
fi

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

.venv/bin/python -m pip install --upgrade pip
if [ "$MODE" = "desktop" ]; then
  .venv/bin/pip install -r requirements-desktop.txt
else
  .venv/bin/pip install -r requirements-core.txt
fi

chmod +x start.sh start_background.sh deploy/install-linux.sh deploy/install-raspberrypi.sh

if [ ! -f ".env" ]; then
  cp .env.example .env
  if [ "$MODE" = "headless" ]; then
    sed -i 's/^SDM_HOST=.*/SDM_HOST=0.0.0.0/' .env
    sed -i 's/^SDM_HEADLESS=.*/SDM_HEADLESS=true/' .env
    sed -i 's/^SDM_AUTO_START=.*/SDM_AUTO_START=true/' .env
  else
    sed -i 's/^SDM_DESKTOP=.*/SDM_DESKTOP=true/' .env
  fi
  echo ".env olusturuldu! Lutfen icine SDM_WEB_PASSWORD ve (isterseniz) platform token'larinizi yazin:"
  echo "  nano $APP_DIR/.env"
fi

if [ "$MODE" = "desktop" ]; then
  mkdir -p "$HOME/.local/share/applications"
  sed "s|@APP_DIR@|$APP_DIR|g" deploy/streamdropminer.desktop > "$HOME/.local/share/applications/streamdropminer.desktop"
  chmod +x "$HOME/.local/share/applications/streamdropminer.desktop"
  echo "Linux uygulama menusu kisayolu eklendi."
fi

if [ "$INSTALL_SYSTEMD" = "true" ]; then
  USER_NAME="$(id -un)"
  TMP_UNIT="$(mktemp)"
  sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@USER@|$USER_NAME|g" -e "s|^MemoryMax=.*|MemoryMax=$MEMORY_LIMIT|" deploy/streamdropminer.service > "$TMP_UNIT"
  echo "systemd servisi kuruluyor (sudo gerekir)..."
  sudo cp "$TMP_UNIT" /etc/systemd/system/streamdropminer.service
  rm -f "$TMP_UNIT"
  sudo systemctl daemon-reload
  sudo systemctl enable streamdropminer.service
  sudo systemctl restart streamdropminer.service
  echo "Servis aktif! Durum: sudo systemctl status streamdropminer"
  echo "Gunluk: sudo journalctl -u streamdropminer -f"
else
  echo "Kurulum tamamlandi! Baslatmak icin: ./start.sh"
fi
