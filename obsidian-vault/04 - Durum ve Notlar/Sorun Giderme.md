---
tags: [durum, sorun-giderme]
updated: 2026-12-29
---

# Sorun Giderme

← [[00 - Ana Sayfa (MOC)]] · [[Durum Notu (durum.md)]]

> [!tip] Önce hata denetimi
> **Ayarlar → Sistem → Hata denetimi**, botta `/denetim` ya da `python main.py --check`. Ayrıntı: [[Hata Denetimi]].

- **Twitch `failed integrity check` / `401`:** **Kodla giriş yap** düğmesini kullanın ve kodu kendi tarayıcınızda `twitch.tv/activate` sayfasında onaylayın. Eklentiden veya çerezden gelen web oturumuna Twitch kampanya listesini vermez.
- **Twitch ilerlemesi artmıyor:** Madencilik sırasında aynı Twitch hesabıyla tarayıcıda başka yayın izlemeyin; gerekiyorsa `AvailableDrops` doğrulamasını açın.
- **Biten ödül alınmıyor:** Oyun hesabını *Envanter → Oyun hesabı bağlı değil* bölümünden bağlayın; ödül sonraki denemede alınır.
- **Kanal puanı gelmiyor:** Hesabın çalışma biçimini *Drop + puan* ya da *Yalnızca puan* yapın.
- **Kick `ws_hls` ilerlemiyor:** Ayarlar → Kick izleme yöntemini **Tarayıcı Lite** yapıp kalıcı profili açın ya da *İzleme ve kota* bölümünden Kick'i **En düşük kalite** yapın.
- **HTTP `403` / Cloudflare / CAPTCHA:** [[Durum Notu (durum.md)]] — doğrulamayı normal tarayıcı penceresinde tamamlayıp eklentiyle oturumu yenileyin (Pi için: [[Raspberry Pi Uzaktan Yönetim]]).
- **`Başka bir örnek zaten çalışıyor` (kod `2`):** `data/lock.file` kilidi aktiftir; sistem tepsisindeki açık örneği kapatın veya `--allow-multiple` kullanın.
- **`browser-cookie3` kilit hatası:** Chrome/Edge açıkken çerez veritabanı kilitlenir; tarayıcıyı kısa süre kapatın veya eklenti / `cookies.txt` kullanın.
- **Hata ayıklama:** Ayarlar → *Hata Ayıklama JSON İndir* (`/api/debug/dump`) — tüm gizli anahtarlar maskelenir.
- **"Panel bu alan adından açılamıyor":** Şifresiz panel yalnızca IP, `localhost` veya yerel ağ adıyla açılır. Kendi alan adınız için `SDM_PUBLIC_URL` yazın ya da panele şifre koyun.
- **Yeni tünel adresi evde açılmıyor:** Bazı ağlar DNS sorularını kendileri yanıtlar ve erken sorulan adresin "yok" yanıtını saklar. Program bu yüzden kaydı TCP ile sorar ve hazır olunca adresi gösterir. Yine açılmazsa tüneli yeniden başlatın; adres değişir.
- **Steam bir gün sonra çıkış yapıyor:** Giriş penceresi veya güncel eklentiyle bağlanın; program `steamRefresh_steam` çereziyle oturumu kendisi yeniler.
- **Hesapta "Bu bağlantıyla internete çıkılamadı":** Hesabın proxy'si ya da VPN'i yanıt vermiyor. Hesap bilerek bekler, asıl IP adresine dönmez. Adresi ya da WireGuard ayarını düzeltin veya *Genel ayar* seçin: [[Hesap Başına Proxy ve VPN]].
- **VPN seçeneği kapalı:** Cihazda `wireproxy` yok. Raspberry Pi'de kurulum dosyasında `INSTALL_VPN="evet"` yapıp yeniden çalıştırın.
- **Steam profilinde oyunların bir kısmı çıkıyor:** Steam tam listeyi oturum açmadan göstermez. Ücretsiz anahtar yazın ya da Steam hesabınızı bağlayın: [[Steam Profilinden Oyun Okuma]].
- **Steam "çok sık istek" diyor:** Birkaç dakika bekleyip yeniden deneyin.
- **Giriş penceresi açılıp kapanıyor (Raspberry Pi):** Bellek sınırı dolmuş olabilir; [[Raspberry Pi Kurulum Dosyası]] içindeki `MEMORY_LIMIT` değerini yükseltin.
- **SOCKS proxy:** `pip install "httpx[socks]" "python-socks[asyncio]"` gerekir.
