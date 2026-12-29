#!/usr/bin/env bash
# streamdropminer — Raspberry Pi OS / Debian için servis kurulumu ve güncellemesi
#
#   sudo ./deploy/install-raspberrypi.sh
#
# Aşağıdaki ayarları bu dosyada değiştirip betiği yeniden çalıştırabilirsiniz: kayıtlı hesaplar, .env içindeki
# değerler ve veriler korunur. Ayarlar tek seferlik olarak komut satırından da verilebilir:
#
#   sudo ./deploy/install-raspberrypi.sh MEMORY_LIMIT=700M STEAM_GAMES=profil
#
# Şifre ve belirteçleri bu dosyaya yazmayın; betik sorar ve yalnızca cihazdaki .env dosyasına kaydeder.

# ------------------------------------------------------------------ AYARLAR

# Servisin kullanabileceği en çok bellek (ör. 400M, 512M, 1G). Panel içindeki giriş penceresi de bu sınıra sayılır.
# Bellek dolarsa önce giriş penceresi kapanır, bot çalışmayı sürdürür.
MEMORY_LIMIT="512M"

# Steam oyunlarınız nasıl okunsun?
#   profil : herkese açık Steam profilinizden okunur, Chromium GEREKMEZ
#   hesap  : panelden Steam hesabınıza giriş yaparsınız, Chromium kurulur
#   hayir  : okunmaz
#   sor    : kurulum sırasında sorulur
STEAM_GAMES="sor"

# STEAM_GAMES="profil" için adres (ör. https://steamcommunity.com/id/kullanici-adi). Boşsa sorulur.
STEAM_PROFILE=""

# Hesapları panelin içindeki giriş penceresinden eklemek için Chromium kurulsun mu? (yaklaşık 700 MB disk)
#   evet | hayir | sor
INSTALL_CHROMIUM="sor"

# Paneli internetten ve Telegram içinden açmak için cloudflared kurulsun mu?   evet | hayir | sor
REMOTE_ACCESS="sor"

# Hesap başına VPN (WireGuard) için wireproxy kurulsun mu? Hesap başına proxy için gerekmez.   evet | hayir | sor
INSTALL_VPN="hayir"

# Yeni kurulumda panelin portu. Kurulu programda .env içindeki SDM_PORT geçerlidir.
PORT="8765"

APP_DIR="/opt/streamdropminer"
DATA_DIR="/var/lib/streamdropminer"
SERVICE_USER="streamdropminer"

# -------------------------------------------------------------- AYARLAR SONU

set -euo pipefail

SETTINGS="MEMORY_LIMIT STEAM_GAMES STEAM_PROFILE INSTALL_CHROMIUM REMOTE_ACCESS INSTALL_VPN PORT APP_DIR DATA_DIR SERVICE_USER"
SERVICE="streamdropminer"
UNIT="/etc/systemd/system/$SERVICE.service"
BACKUP="/var/backups/streamdropminer-onceki.tgz"
CODE=(main.py dropminer deploy requirements-core.txt .env.example README.md THIRD_PARTY_NOTICES.md)
WIREPROXY_VERSION="v1.1.3"

say() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nHATA: %s\n' "$*" >&2; exit 1; }
set -E
trap 'printf "\nHATA: Kurulum %s. satırda durdu: %s\n" "$LINENO" "$BASH_COMMAND" >&2' ERR

for arg in "$@"; do
  name="${arg%%=*}"
  [[ "$arg" == *=* && " $SETTINGS " == *" $name "* ]] || fail "Bilinmeyen ayar: $arg (kullanılabilenler: $SETTINGS)"
  printf -v "$name" '%s' "${arg#*=}"
done

check() { # ayar adı, izin verilen değerler
  [[ " $2 " == *" ${!1} "* ]] || fail "$1=\"${!1}\" geçersiz. Yazılabilecekler: $2"
}
check STEAM_GAMES "profil hesap hayir sor"
check INSTALL_CHROMIUM "evet hayir sor"
check REMOTE_ACCESS "evet hayir sor"
check INSTALL_VPN "evet hayir sor"
[[ "$MEMORY_LIMIT" =~ ^([0-9]+[KMG]|infinity)$ ]] || fail "MEMORY_LIMIT=\"$MEMORY_LIMIT\" geçersiz. Örnek: 512M"
[[ "$PORT" =~ ^[0-9]{2,5}$ ]] || fail "PORT=\"$PORT\" geçersiz."
[[ "$SERVICE_USER" =~ ^[a-z_][a-z0-9_-]*$ ]] || fail "SERVICE_USER=\"$SERVICE_USER\" geçersiz."
for path in "$APP_DIR" "$DATA_DIR"; do
  [[ "$path" =~ ^/[A-Za-z0-9._/-]+/[A-Za-z0-9._-]+$ && "$path" != *..* ]] || fail "Klasör adresi geçersiz: $path"
  [[ ! "$path" =~ ^/(home|root|tmp|run|var/tmp)/ ]] || fail "Servis bu klasörü göremez: $path"
done
[ "$(id -u)" = 0 ] || fail "Yönetici yetkisi gerekir: sudo $0"
command -v apt-get >/dev/null && command -v systemctl >/dev/null || fail "Bu betik Raspberry Pi OS ve Debian içindir. Diğer sistemler için: deploy/install-linux.sh"

SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd / # betiğin çağrıldığı klasör silinmiş ya da servise kapalı olabilir
ENV_FILE="$APP_DIR/.env"
ASK=""; [ -t 0 ] && ASK=1
UPDATE=""; [ -f "$ENV_FILE" ] && UPDATE=1

env_value() {
  [ -f "$ENV_FILE" ] || return 0
  sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed -e "s/^'\(.*\)'\$/\1/" -e 's/^"\(.*\)"$/\1/'
}
env_set() {
  sed -i "/^$1=/d" "$ENV_FILE"
  if [[ "$2" =~ ^[A-Za-z0-9._:/@+=,-]*$ ]]; then printf '%s=%s\n' "$1" "$2"; else printf "%s='%s'\n" "$1" "$2"; fi >> "$ENV_FILE"
}
env_add() { # yalnızca boş olan değeri yazar; kullanıcının ayarı değişmez
  [ -n "$(env_value "$1")" ] || env_set "$1" "$2"
}
yes_no() { # soru, varsayılan (evet|hayir)
  local answer hint="[e/H]"
  [ "$2" = evet ] && hint="[E/h]"
  [ -n "$ASK" ] || { echo "$2"; return; }
  while true; do
    read -rp "$1 $hint " answer || answer=""
    case "${answer,,}" in
      "") echo "$2"; return ;;
      e|evet) echo evet; return ;;
      h|hayir|hayır) echo hayir; return ;;
    esac
  done
}
read_secret() { # soru -> yanıt; tırnak ve ters bölü .env dosyasında yanlış okunur
  local answer
  while true; do
    read -rsp "$1" answer || answer=""
    echo >&2
    [[ "$answer" != *[\'\\]* ]] && break
    echo "Tek tırnak (') ve ters bölü (\\) kullanılamaz." >&2
  done
  printf '%s' "$answer"
}

# --- Sorular (hepsi başta sorulur, sonra kurulum beklemeden sürer)

if [ "$STEAM_GAMES" = sor ]; then
  STEAM_GAMES=hayir
  if [ -n "$(env_value SDM_STEAM_PROFILE)" ]; then
    STEAM_GAMES=profil
  elif [ -n "$ASK" ]; then
    cat <<'TXT'

Steam oyunlarınız nasıl okunsun? (Oyun listenizi Steam'den doldurmak için)
  1) Herkese açık profilimden okunsun — Chromium gerekmez
  2) Panelden Steam hesabıma giriş yapacağım — Chromium kurulur (yaklaşık 700 MB)
  3) Okunmasın
TXT
    read -rp "Seçiminiz [1]: " answer || answer=3
    case "$answer" in 2) STEAM_GAMES=hesap ;; 3) STEAM_GAMES=hayir ;; *) STEAM_GAMES=profil ;; esac
  fi
fi
if [ "$STEAM_GAMES" = profil ] && [ -z "$STEAM_PROFILE$(env_value SDM_STEAM_PROFILE)" ] && [ -n "$ASK" ]; then
  read -rp "Steam profil adresiniz: " STEAM_PROFILE || true
fi
STEAM_KEY=""
if [ "$STEAM_GAMES" = profil ] && [ -z "$(env_value SDM_STEAM_API_KEY)" ] && [ -n "$ASK" ]; then
  echo "Profil tek başına oyunların bir bölümünü gösterir. Ücretsiz Web API anahtarıyla hepsi okunur: https://steamcommunity.com/dev/apikey"
  while true; do
    STEAM_KEY="$(read_secret "Steam Web API anahtarı (isteğe bağlı, sonra panelden de yazılabilir): ")"
    [[ "$STEAM_KEY" =~ ^([0-9A-Fa-f]{32})?$ ]] && break
    echo "Anahtar 32 harf ve rakamdan oluşur."
  done
fi

HAS_CHROMIUM=""; { command -v chromium || command -v chromium-browser; } >/dev/null && HAS_CHROMIUM=1
if [ "$STEAM_GAMES" = hesap ]; then
  [ "$INSTALL_CHROMIUM" != hayir ] || echo "Not: STEAM_GAMES=\"hesap\" giriş penceresi ister; Chromium kurulmazsa Steam'e çerez dosyasıyla girebilirsiniz."
  [ "$INSTALL_CHROMIUM" != sor ] || INSTALL_CHROMIUM=evet
fi
if [ "$INSTALL_CHROMIUM" = sor ]; then
  if [ -n "$HAS_CHROMIUM" ]; then INSTALL_CHROMIUM=evet
  else INSTALL_CHROMIUM="$(yes_no "Kick gibi hesapları panelin içindeki giriş penceresinden eklemek için Chromium kurulsun mu? (yaklaşık 700 MB)" hayir)"; fi
fi
if [ "$REMOTE_ACCESS" = sor ]; then
  if [ -n "$UPDATE" ]; then REMOTE_ACCESS=hayir # kurulu programda panelden açılıp kapatılır
  else REMOTE_ACCESS="$(yes_no "Panel internetten ve Telegram içinden açılsın mı? (cloudflared kurulur, şifre zorunludur)" hayir)"; fi
fi
[ "$INSTALL_VPN" != sor ] || INSTALL_VPN="$(yes_no "Hesap başına VPN (WireGuard) için wireproxy kurulsun mu?" hayir)"

PASSWORD="" BOT_TOKEN="" CHAT_ID="" MADE_PASSWORD=""
if [ -z "$(env_value SDM_WEB_PASSWORD)" ]; then
  [ -z "$ASK" ] || PASSWORD="$(read_secret "Panel şifresi (boş bırakırsanız güçlü bir şifre üretilir): ")"
  if [ -z "$PASSWORD" ]; then
    PASSWORD="$(od -An -N 12 -tx1 /dev/urandom | tr -d ' \n')"
    MADE_PASSWORD=1
  fi
fi
if [ -z "$UPDATE" ] && [ -n "$ASK" ]; then
  BOT_TOKEN="$(read_secret "Telegram bot anahtarı (isteğe bağlı, boş geçilebilir): ")"
  if [ -n "$BOT_TOKEN" ]; then
    while [[ ! "$CHAT_ID" =~ ^[0-9]+$ ]]; do read -rp "Botu kullanacak kişinin sayısal Telegram kimliği: " CHAT_ID || fail "Telegram kimliği gerekli."; done
  fi
fi

# --- Ön denetim: eksik varsa hiçbir şeye dokunmadan durulur

NEEDED_MB=400
[ "$INSTALL_CHROMIUM" != evet ] || [ -n "$HAS_CHROMIUM" ] || NEEDED_MB=1300
FREE_MB="$(df -Pm / | awk 'NR == 2 { print $4 }')"
[ "$FREE_MB" -ge "$NEEDED_MB" ] || fail "Diskte $FREE_MB MB boş yer var, en az $NEEDED_MB MB gerekir."
getent hosts pypi.org >/dev/null || fail "İnternete ya da DNS sunucusuna ulaşılamıyor. Bağlantıyı kontrol edip yeniden deneyin."
if [ -z "$UPDATE" ] && command -v ss >/dev/null && [ -n "$(ss -Hltn "sport = :$PORT")" ]; then
  fail "$PORT portunu başka bir program kullanıyor. PORT ayarına başka bir sayı yazın."
fi

# --- Paketler

PACKAGES=()
need() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q "ok installed" || PACKAGES+=("$1"); }
for package in python3 python3-venv ca-certificates curl; do need "$package"; done
if [ "$INSTALL_CHROMIUM" = evet ]; then
  if [ -z "$HAS_CHROMIUM" ]; then
    apt-cache show chromium >/dev/null 2>&1 && PACKAGES+=(chromium) || PACKAGES+=(chromium-browser)
  fi
  need xvfb
fi
if [ "${#PACKAGES[@]}" -gt 0 ]; then
  say "Paketler kuruluyor: ${PACKAGES[*]}"
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends -o APT::Keep-Downloaded-Packages=false "${PACKAGES[@]}"
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || fail "Python 3.10 veya yenisi gerekir. Raspberry Pi OS'in Bookworm ya da daha yeni sürümünü kullanın."

if [ "$REMOTE_ACCESS" = evet ] && ! command -v cloudflared >/dev/null; then
  say "cloudflared kuruluyor (Cloudflare'in kendi paket deposundan)"
  install -d -m 0755 /usr/share/keyrings
  curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
  echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" > /etc/apt/sources.list.d/cloudflared.list
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o APT::Keep-Downloaded-Packages=false cloudflared
fi

if [ "$INSTALL_VPN" = evet ] && ! command -v wireproxy >/dev/null; then
  case "$(dpkg --print-architecture)" in
    arm64) arch=arm64 sum=370e00bd2167960d1ecd1c3c1439715bbaa94a0a110a2040468670c9af6021b6 ;;
    armhf) arch=arm sum=19bbc5571f8f7a00e35f6f0d653201f25de2ce1a25659e4a45fb9e00929c954c ;;
    amd64) arch=amd64 sum=e88c1d090740373fc606c1bafd81d9a5eadc642cce5667616e20e9d7a444f51c ;;
    *) fail "wireproxy bu işlemci için hazır sunulmuyor. INSTALL_VPN=\"hayir\" yapıp yeniden deneyin." ;;
  esac
  say "wireproxy $WIREPROXY_VERSION kuruluyor"
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/w.tgz" "https://github.com/windtf/wireproxy/releases/download/$WIREPROXY_VERSION/wireproxy_linux_$arch.tar.gz"
  echo "$sum  $tmp/w.tgz" | sha256sum --check --quiet || { rm -rf "$tmp"; fail "wireproxy dosyası beklenen dosya değil; kurulmadı."; }
  tar -xzf "$tmp/w.tgz" -C "$tmp" wireproxy
  install -m 0755 "$tmp/wireproxy" /usr/local/bin/wireproxy
  rm -rf "$tmp"
fi

# --- Kullanıcı, klasörler ve Python ortamı

if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  say "Servis kullanıcısı oluşturuluyor: $SERVICE_USER"
  useradd --system --user-group --home-dir "$DATA_DIR" --no-create-home --shell /usr/sbin/nologin "$SERVICE_USER"
fi
install -d -m 0755 "$APP_DIR"
install -d -m 0700 -o "$SERVICE_USER" -g "$SERVICE_USER" "$DATA_DIR"

say "Python ortamı hazırlanıyor"
[ -x "$APP_DIR/.venv/bin/python" ] || python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$SOURCE/requirements-core.txt"

if [ "$STEAM_GAMES" = profil ] && [ -n "$STEAM_PROFILE" ]; then
  STEAM_PROFILE="$(cd "$SOURCE" && PYTHONDONTWRITEBYTECODE=1 "$APP_DIR/.venv/bin/python" - "$STEAM_PROFILE" <<'PY'
import sys
from dropminer.models import profile_path
try:
    print(profile_path(sys.argv[1]))
except ValueError as exc:
    sys.exit(f"{exc}")
PY
)" || fail "Steam profil adresi kabul edilmedi. Adresi düzeltip yeniden çalıştırın."
fi

# --- Program dosyaları

RESTORE="sudo systemctl stop $SERVICE; sudo rm -rf $APP_DIR/dropminer; sudo tar -xzf $BACKUP -C $APP_DIR; sudo systemctl start $SERVICE"
if [ "$SOURCE" != "$(cd "$APP_DIR" && pwd -P)" ]; then
  for item in main.py dropminer/engine.py; do [ -f "$SOURCE/$item" ] || fail "Program dosyaları bulunamadı: $SOURCE/$item"; done
  if [ -d "$APP_DIR/dropminer" ]; then
    say "Önceki sürüm yedekleniyor: $BACKUP"
    install -d -m 0755 "$(dirname "$BACKUP")"
    present=()
    for item in "${CODE[@]}"; do [ ! -e "$APP_DIR/$item" ] || present+=("$item"); done
    tar -C "$APP_DIR" --exclude=__pycache__ -czf "$BACKUP" "${present[@]}"
    trap '[ $? = 0 ] || printf "\nKurulum yarıda kaldı. Önceki sürüme dönmek için:\n  %s\n" "$RESTORE" >&2' EXIT
    systemctl stop "$SERVICE" 2>/dev/null || true
  fi
  say "Program dosyaları kopyalanıyor: $APP_DIR"
  rm -rf "$APP_DIR/dropminer.yeni"
  mkdir "$APP_DIR/dropminer.yeni"
  tar -C "$SOURCE" --exclude=__pycache__ -cf - "${CODE[@]}" | tar -C "$APP_DIR/dropminer.yeni" --no-same-owner -xf -
  rm -rf "$APP_DIR/dropminer"
  cp -a "$APP_DIR/dropminer.yeni/." "$APP_DIR/"
  rm -rf "$APP_DIR/dropminer.yeni"
fi
for item in "${CODE[@]}"; do chown -R root:root "$APP_DIR/$item"; chmod -R u=rwX,go=rX "$APP_DIR/$item"; done
chmod 0755 "$APP_DIR"/deploy/*.sh
"$APP_DIR/.venv/bin/python" -m compileall -q "$APP_DIR/main.py" "$APP_DIR/dropminer"

# --- Ayar dosyası

if [ ! -f "$ENV_FILE" ]; then
  (umask 077; echo "# Bütün seçenekler ve açıklamaları: $APP_DIR/.env.example" > "$ENV_FILE")
fi
env_add SDM_HOST 0.0.0.0
env_add SDM_PORT "$PORT"
env_add SDM_HEADLESS true
env_add SDM_NO_BROWSER true
env_add SDM_NO_TRAY true
env_add SDM_AUTO_START true
env_add SDM_DATA_DIR "$DATA_DIR"
[ -z "$PASSWORD" ] || env_add SDM_WEB_PASSWORD "$PASSWORD"
[ "$REMOTE_ACCESS" != evet ] || env_add SDM_REMOTE_ACCESS true
[ "$STEAM_GAMES" != profil ] || [ -z "$STEAM_PROFILE" ] || env_set SDM_STEAM_PROFILE "$STEAM_PROFILE"
[ -z "$STEAM_KEY" ] || env_add SDM_STEAM_API_KEY "$STEAM_KEY"
if [ -n "$BOT_TOKEN" ]; then
  env_add SDM_TELEGRAM_BOT_TOKEN "$BOT_TOKEN"
  env_add SDM_TELEGRAM_CHAT_ID "$CHAT_ID"
  env_add SDM_TELEGRAM_COMMANDS true
fi
chown "root:$SERVICE_USER" "$ENV_FILE"
chmod 0640 "$ENV_FILE"

# --- systemd servisi

say "Servis yazılıyor: $UNIT (bellek sınırı $MEMORY_LIMIT)"
cat > "$UNIT" <<UNIT
# Bu dosyayı deploy/install-raspberrypi.sh yazar; bellek sınırını oradaki MEMORY_LIMIT ile değiştirin.
[Unit]
Description=streamdropminer - Dusuk Kotali Coklu Platform Drop Madencisi
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_USER
WorkingDirectory=$DATA_DIR
EnvironmentFile=$ENV_FILE
Environment=PYTHONUNBUFFERED=1
ExecStart=$APP_DIR/.venv/bin/python $APP_DIR/main.py --headless
Restart=always
RestartSec=10
MemoryMax=$MEMORY_LIMIT
OOMPolicy=continue
UMask=0077
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=$DATA_DIR

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --quiet "$SERVICE"
systemctl restart "$SERVICE"
trap - EXIT

# --- Denetim

PORT="$(env_value SDM_PORT)"
for _ in $(seq 60); do
  if curl -fs -m 3 -o /dev/null "http://127.0.0.1:$PORT/api/health"; then
    say "Kurulum tamam. Panel: http://$(hostname -I | cut -d' ' -f1):$PORT"
    [ -z "$MADE_PASSWORD" ] || [ -z "$ASK" ] || echo "    Panel şifresi: $PASSWORD"
    [ -z "$MADE_PASSWORD" ] || [ -n "$ASK" ] || echo "    Panel için şifre üretildi: sudo grep SDM_WEB_PASSWORD $ENV_FILE"
    [ "$STEAM_GAMES" != profil ] || echo "    Steam oyunları: panelde Oyunlar > Steam'den ekle"
    echo "    Günlük: sudo journalctl -u $SERVICE -f"
    CHECK="$APP_DIR/.venv/bin/python -B $APP_DIR/main.py --env-file $ENV_FILE --check"
    echo "    Hata denetimi: sudo $CHECK"
    say "Hata denetimi yapılıyor"
    sleep 30 # hesaplar, bot ve tünel bağlansın
    $CHECK || true
    exit 0
  fi
  sleep 1
done
journalctl -u "$SERVICE" -n 20 --no-pager >&2 || true
[ -z "$UPDATE" ] || [ ! -f "$BACKUP" ] || printf '\nÖnceki sürüme dönmek için:\n  %s\n' "$RESTORE" >&2
fail "Servis başladı ama panel yanıt vermiyor. Yukarıdaki günlük satırlarına bakın."
