#!/data/data/com.termux/files/usr/bin/bash
# Android Termux uzerinde dogrudan Python madencisini (PC/Raspberry Pi olmadan) calistirir.
set -euo pipefail

echo "=== streamdropminer — Termux Kurulumu ==="
pkg update -y
pkg install -y python git

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

python -m pip install --upgrade pip
pip install -r requirements-core.txt

if [ ! -f ".env" ]; then
  cp .env.example .env
  sed -i 's/^SDM_HOST=.*/SDM_HOST=127.0.0.1/' .env
  sed -i 's/^SDM_HEADLESS=.*/SDM_HEADLESS=true/' .env
fi

echo ""
echo "Kurulum tamamlandi! Arka planda uykuya gecmemesi icin:"
echo "  termux-wake-lock"
echo "  cd $APP_DIR && python main.py --headless"
echo "Tarayicinizda veya streamdropminer Android uygulamasinda http://127.0.0.1:8765 adresini acin."
