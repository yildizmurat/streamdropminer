---
tags: [mimari, ozellik, bakim]
updated: 2026-12-29
---

# Hata Denetimi

← [[00 - Ana Sayfa (MOC)]] · [[Proje Mimarisi]] · [[Sorun Giderme]]

Program kendini dener, neyin bozuk olduğunu ve nasıl düzeleceğini söyler. Ayar değiştirmez, izlemeyi durdurmaz.

## Nereden çalışır
| Yer | Nasıl |
| :--- | :--- |
| Panel ve Mini App | **Ayarlar → Sistem → Hata denetimi → Denetle** |
| Telegram | `/denetim` (`/check`) ya da yardım ekranındaki düğme; yalnızca bot sahibi |
| Komut satırı | `python main.py --check` |
| Kurulum dosyası | [[Raspberry Pi Kurulum Dosyası]] sonunda kendiliğinden |

Raspberry Pi'de:
```bash
sudo /opt/streamdropminer/.venv/bin/python -B /opt/streamdropminer/main.py --env-file /opt/streamdropminer/.env --check
```
Çıkış kodu: `0` sorun yok (uyarı olabilir), `1` hata var, `2` programa ulaşılamadı ya da yetki yok.

## Neye bakar
- **Cihaz:** veri klasörüne yazma, boş disk, servisin bellek sınırı ve sınır yüzünden kapatılan süreçler.
- **Ağ:** internet, genel proxy, cihazın saati (yanlış saat oturumları ve Telegram girişini bozar).
- **Bağlantılar:** Telegram botu, tünelin adresi, Steam anahtarı.
- **Günlük:** son 24 saatin hata ve uyarıları.
- **Hesaplar:** oturum, hesabın kendi proxy ya da VPN'i (IP gerçekten farklı mı), izleme işinin çalışması, ilerlemenin durması, bekleyen ödüller, elle seçilmiş kampanya.

## Kod
- `dropminer/checkup.py` (`Checkup.run`): bölümler yan yana çalışır, her birinin süresi 30 saniyeyle sınırlıdır; birinin hatası öbürlerini engellemez. Aynı anda gelen istekler tek denetimi paylaşır.
- `POST /api/check`, `main.py` içinde `_run_check`, `telegram_bot.py` içinde `_check`.
- Bulgular Türkçe ve İngilizcedir; panel başka dilde ise İngilizcesi gösterilir.
- `tests/test_checkup.py`
