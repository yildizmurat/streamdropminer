---
tags: [mimari, ozellik, proxy, vpn]
updated: 2026-12-29
---

# Hesap Başına Proxy ve VPN

← [[00 - Ana Sayfa (MOC)]] · [[Proje Mimarisi]]

Her hesap internete kendi yolundan çıkabilir: **Ayarlar → Hesaplar → hesap kartı → Bağlantı ve IP**. *Görünen IP'yi göster* düğmesi, sitelerin o hesabı hangi IP ve ülkeyle gördüğünü ölçer.

| Seçenek | Açıklama |
| :--- | :--- |
| Genel ayar | **Ayarlar → Sistem** içindeki proxy (boşsa cihazın kendi IP adresi) |
| Doğrudan | Genel proxy olsa bile kullanılmaz |
| Kendi proxy'si | `http://`, `https://` veya `socks5://`; kullanıcı adı ve parola olabilir |
| Kendi VPN'i | WireGuard ayarı (`.conf`); cihazda `wireproxy` gerekir |

> [!important] Asıl IP adresine dönüş yok
> Proxy ya da VPN çalışmıyorsa hesap bekler; hiçbir zaman kendiliğinden cihazın kendi IP adresiyle bağlanmaz.

## Nasıl çalışır
- `MinerEngine.account_config(hesap)` hesabın kendi `proxy_url` değerini verir. Sağlayıcıların bütün trafiği (HTTP, Twitch PubSub, Kick bağlantısı, tarayıcı işçileri ve giriş pencereleri) bu değeri okur.
- `dropminer/vpn.py`: hesap başına bir `wireproxy` süreci. VPN'i yalnızca bu cihazda duran bir SOCKS5 adresi olarak sunar; yönetici yetkisi istemez, cihazın ağ ayarlarını ve diğer programları değiştirmez.
- `dropminer/proxy_relay.py`: Chromium proxy adresinde parola kabul etmez. Giriş penceresi açıkken çalışan küçük yerel aktarıcı parolayı ekler.
- Giriş penceresinde WebRTC'nin proxy dışına çıkması kapatılır (`--webrtc-ip-handling-policy`).

## Gizlilik
- WireGuard ayarında yalnızca bilinen satırlar tutulur (`PostUp` gibi komutlar atılır), değerler denetlenir. Dosya `data/vpn/` içinde `0600` izniyle durur ve panele geri gönderilmez.
- Proxy parolası hata ayıklama dosyasında maskelenir.

## Gerçek sunucularla deneme (29.12.2026)
Pi'de, ayrı bir ağ alanında çalışan WireGuard sunucusu ve parola isteyen iki proxy ile:
- VPN verilen hesap tünelden geçti; aynı anda öbür hesaptan tünele tek bayt gitmedi.
- VPN sunucusu kapatılınca hesap bağlanamadı, cihazın kendi IP adresine dönmedi.
- HTTP ve SOCKS5 proxy parolayla çalıştı; yanlış parola *"Proxy kullanıcı adını ya da parolayı kabul etmedi"* diye gösteriliyor.
- Giriş penceresi (Chromium) üç yoldan da 512 MB sınırıyla açıldı.

Ücretli bir VPN hizmeti denenmedi. Hizmetin verdiği WireGuard `.conf` dosyası yeterlidir.

## Kısıtlar
- OpenVPN desteklenmez.
- SOCKS için `httpx[socks]` ve `python-socks[asyncio]` gerekir (`requirements-core.txt` içinde vardır).
- `wireproxy` Raspberry Pi'de [[Raspberry Pi Kurulum Dosyası]] içindeki `INSTALL_VPN="evet"` ile kurulur. Başka yerdeyse `SDM_WIREPROXY` ile yolu verilir.
- Android'in kendi motorunda yoktur.
- Birden çok hesap kullanmadan önce platformun kurallarına bakılmalıdır.
