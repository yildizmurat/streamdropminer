# Troubleshooting / Sorun Giderme

[🇬🇧 English](#english) | [🇹🇷 Türkçe](#turkce)

---

<a id="english"></a>
## 🇬🇧 English

- **Twitch `failed integrity check` / `401`:** Log in again using the desktop browser login window (generates an Android OAuth token) or transfer a fresh `auth-token` via the companion extension.
- **Twitch progress stalls or jumps:** Avoid watching another stream in your browser on the **same Twitch account** while mining (known TwitchDropsMiner limitation). Also enable `available_drops_check` if a general-directory stream isn't advancing drops.
- **Kick progress doesn't move in `ws_hls` mode:** Switch *Kick Watch Mode* in Settings to **Browser Lite** (desktop) and use a persistent profile.
- **HTTP `403` / Cloudflare / CAPTCHA challenge:** `streamdropminer` does not bypass security checks (see `durum.md`). Complete the verification in a normal browser window (or on a Raspberry Pi, via **Raspberry Pi Connect** / **VNC** over Tailscale) and sync/re-import cookies using the companion extension.
- **`Another instance is already running` (exit code 2):** A `data/lock.file` lock is active. Close the existing running instance (check system tray) or launch with `--allow-multiple`.
- **`browser-cookie3` fails while Chrome/Edge is open:** Chromium locks its cookie database while running. Close the browser briefly, or use the companion extension / `cookies.txt` import instead.
- **Debug Dump:** In *Settings → Download Debug JSON* (`/api/debug/dump`), export a sanitized snapshot (webhooks, Telegram token, proxy credentials, and session tokens are redacted).

---

<a id="turkce"></a>
## 🇹🇷 Türkçe

- **Twitch `failed integrity check` / `401`:** Masaüstü giriş penceresiyle tekrar giriş yapın (Android OAuth token üretir) veya tarayıcı eklentisinden güncel `auth-token` aktarın.
- **Twitch ilerlemesi artmıyor veya takılıyor:** Madencilik sırasında **aynı Twitch hesabıyla** tarayıcıda başka bir yayın izlemeyin (bilinen TwitchDropsMiner kısıtı). Genel kategorideki bir yayıncı ilerleme saymıyorsa Ayarlar'dan `AvailableDrops` doğrulamasını açın.
- **Kick `ws_hls` modunda ilerleme artmıyor:** Ayarlar → *Kick İzleme Modu*'nu **Tarayıcı Lite** (masaüstü) yapıp kalıcı profili açık bırakın.
- **HTTP `403` / Cloudflare / CAPTCHA uyarısı:** `streamdropminer` güvenlik kontrollerini otomatik aşmaz (bkz. `durum.md`). Doğrulamayı normal tarayıcı penceresinde (Raspberry Pi'de **Raspberry Pi Connect** veya Tailscale + **VNC** ile) tamamlayıp eklenti üzerinden oturumu yenileyin.
- **`Başka bir örnek zaten çalışıyor` (çıkış kodu 2):** `data/lock.file` kilidi aktiftir. Sistem tepsisindeki açık örneği kapatın veya `--allow-multiple` ile başlatın.
- **`browser-cookie3` Chrome/Edge açıkken hata veriyor:** Chromium çalışırken çerez veritabanını kilitler. Tarayıcıyı kısa süre kapatın veya bunun yerine eşlikçi eklentiyi / `cookies.txt` içe aktarmayı kullanın.
- **Hata Ayıklama JSON:** *Ayarlar → Hata Ayıklama JSON İndir* (`/api/debug/dump`) ile gizli anahtarları (webhook, Telegram token, proxy şifresi, oturum token'ları) maskelenmiş bir özet alabilirsiniz.
