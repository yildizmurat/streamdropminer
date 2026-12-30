Low-bandwidth, multi-platform stream drop miner for **10 platforms**. By default it downloads no video.

**10 platform** için düşük kotalı drop madencisi. Varsayılan ayarda video indirmez.

### Highlights

- **New web panel:** Home, Discover, Games, Channels, Points, Inventory and Settings, with a first-run setup.
- **Several accounts:** up to 10 per platform, each with its own game list and, if you want, its own proxy or WireGuard VPN.
- **Several games at once:** games take turns on one account, or two channels run together (experimental).
- **Telegram bot and Mini App:** follow and control the app from Telegram. Works only in private chat, for you and the people you allow.
- **Remote access:** open the panel through a Cloudflare tunnel, without forwarding a port. Needs a panel password.
- **Sign in from anywhere:** the site's own sign-in page opens inside the panel, so headless devices need no cookie files.
- **Add games from Steam:** from your public profile, with an optional free Web API key.
- **Problem check:** in the panel, with `/check` in Telegram or `--check` on the command line.
- **Raspberry Pi installer:** `deploy/install-raspberrypi.sh` in the source code; memory limit and options are at the top of the file.

### Yenilikler

- **Yeni web paneli:** Ana Sayfa, Keşfet, Oyunlar, Kanallar, Puanlar, Envanter, Ayarlar ve ilk kurulum sihirbazı.
- **Birden çok hesap:** Platform başına 10 hesaba kadar. Her hesabın kendi oyun listesi, isterseniz kendi proxy'si ya da WireGuard VPN'i olur.
- **Birden çok oyun:** Oyunlar bir hesapta sırayla izlenir ya da iki kanal birlikte çalışır (deneysel).
- **Telegram botu ve Mini App:** Programı Telegram'dan izleyip yönetin. Yalnızca özel sohbette, siz ve izin verdiğiniz kişiler için çalışır.
- **Uzaktan erişim:** Panel, port açmadan Cloudflare tüneliyle açılır. Panel şifresi gerekir.
- **Uzaktan giriş:** Sitenin kendi giriş sayfası panelin içinde açılır; ekransız cihazlarda çerez dosyası gerekmez.
- **Steam'den oyun ekleme:** Herkese açık profilinizden, isteğe bağlı ücretsiz Web API anahtarıyla.
- **Hata denetimi:** Panelde, Telegram'da `/denetim` ile ya da komut satırında `--check` ile.
- **Raspberry Pi kurulum dosyası:** Kaynak koddaki `deploy/install-raspberrypi.sh`; bellek sınırı ve seçenekler dosyanın başındadır.

### Downloads / İndirme dosyaları

| Platform | File / Dosya | Notes / Açıklama |
| :--- | :--- | :--- |
| Windows x64 | `streamdropminer-{{TAG}}-windows-x64.zip` | Extract and run `streamdropminer.exe` / Çıkarıp `streamdropminer.exe` dosyasını çalıştırın |
| Linux desktop x64 | `streamdropminer-{{TAG}}-linux-desktop-x64.tar.gz` | `./streamdropminer --desktop` |
| Linux headless x64 | `streamdropminer-{{TAG}}-linux-headless-x64.tar.gz` | `./streamdropminer --headless` |
| Raspberry Pi / ARM64 | `streamdropminer-{{TAG}}-linux-headless-arm64.tar.gz` | 64-bit OS / 64 bit işletim sistemi |
| Android | `streamdropminer-{{TAG}}-android-debug.apk` | Runs on the phone by itself, 9 platforms / Telefonda tek başına çalışır, 9 platform |
| Chrome, Edge, Brave | `streamdropminer-{{TAG}}-chrome-extension.zip` | `chrome://extensions` → *Load unpacked* / *Paketlenmemiş öğe yükle* |
| Firefox | `streamdropminer-{{TAG}}-firefox-extension.xpi` | `about:debugging` → *Load Temporary Add-on* / *Geçici Eklenti Yükle* |

On headless devices copy `.env.example` to `.env` and set `SDM_HOST`, `SDM_PORT` and `SDM_WEB_PASSWORD` first. / Ekransız cihazlarda önce `.env.example` dosyasını `.env` olarak kopyalayıp `SDM_HOST`, `SDM_PORT` ve `SDM_WEB_PASSWORD` satırlarını doldurun.

Checksums are in `SHA256SUMS.txt`. / Dosya özetleri `SHA256SUMS.txt` içindedir.
