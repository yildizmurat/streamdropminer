---
tags: [kurulum, raspberry-pi]
updated: 2026-12-29
---

# Raspberry Pi Kurulum Dosyası

← [[00 - Ana Sayfa (MOC)]] · [[Kurulum]] · [[Raspberry Pi Uzaktan Yönetim]]

`deploy/install-raspberrypi.sh`, Raspberry Pi OS ve Debian'da programı ayrı bir servis kullanıcısıyla kurar ve günceller. Python 3.10 veya yenisi gerekir (Bookworm ve sonrası).

```bash
sudo ./deploy/install-raspberrypi.sh
```

## Ayarlar
Dosyanın başındaki değerler düzenlenir ve betik yeniden çalıştırılır. Aynı adlar tek seferlik olarak komut satırından da verilebilir: `sudo ./deploy/install-raspberrypi.sh MEMORY_LIMIT=700M STEAM_GAMES=profil`

| Ayar | Varsayılan | Anlamı |
| :--- | :--- | :--- |
| `MEMORY_LIMIT` | `512M` | Servisin kullanabileceği en çok bellek |
| `STEAM_GAMES` | `sor` | `profil` (Chromium gerekmez), `hesap` (Chromium kurulur), `hayir` |
| `STEAM_PROFILE` | boş | `STEAM_GAMES="profil"` için profil adresi |
| `INSTALL_CHROMIUM` | `sor` | Panel içindeki giriş penceresi için; yaklaşık 700 MB disk |
| `REMOTE_ACCESS` | `sor` | `cloudflared` kurar ve uzaktan erişimi açar |
| `INSTALL_VPN` | `hayir` | [[Hesap Başına Proxy ve VPN]] için `wireproxy` kurar |
| `PORT`, `APP_DIR`, `DATA_DIR`, `SERVICE_USER` | | Yeni kurulumdaki yerler |

> [!tip] Yalnızca bellek sınırını değiştirmek
> Kurulu kopyadaki dosyada `MEMORY_LIMIT` değerini değiştirip çalıştırın:
> `sudo nano /opt/streamdropminer/deploy/install-raspberrypi.sh`, sonra `sudo /opt/streamdropminer/deploy/install-raspberrypi.sh`

## Ne yapar
1. Soruları başta sorar; `.env` içinde zaten dolu olanları sormaz.
2. Boş diske, DNS'e ve (yeni kurulumda) porta bakar; eksik varsa hiçbir şeye dokunmadan durur.
3. Eksik paketleri kurar, `streamdropminer` sistem kullanıcısını ve klasörleri açar.
4. Önceki sürümü `/var/backups/streamdropminer-onceki.tgz` olarak yedekler, dosyaları `/opt/streamdropminer` içine koyar.
5. `.env` dosyasına yalnızca eksik değerleri ekler; hesaplar ve veriler (`/var/lib/streamdropminer`) yerinde kalır.
6. systemd servisini yazar, başlatır ve panelin yanıt verdiğini denetler. Yanıt gelmezse günlüğü ve geri dönüş komutunu gösterir.
7. [[Hata Denetimi]] yapıp sonucu yazar. Yarıda kalırsa hangi satırda durduğunu söyler.

> [!warning] Şifre ve belirteçler
> Kurulum dosyasına yazılmaz. Betik bunları sorar ve yalnızca cihazdaki `.env` dosyasına (izin `0640`) kaydeder.

## Bellek sınırı dolarsa
Panel içindeki giriş penceresi de aynı sınıra sayılır. `OOMPolicy=continue` sayesinde bellek dolunca Chromium kapanır, bot çalışmayı sürdürür. Pi'de 512 MB ile giriş penceresinin açıldığı ölçüldü.
