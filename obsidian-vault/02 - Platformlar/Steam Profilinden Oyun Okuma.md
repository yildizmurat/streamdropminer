---
tags: [platform, steam, ozellik]
updated: 2026-12-29
---

# Steam Profilinden Oyun Okuma

← [[Steam, YouTube ve Facebook Gaming]] · [[00 - Ana Sayfa (MOC)]]

Panelde **Oyunlar → Steam'den ekle** penceresine herkese açık profilin adresi yazılır. Giriş ve Chromium gerekmez. Bulunan oyunlar listeye kendiliğinden eklenmez; kullanıcı seçer.

## Ne kadarı okunur
Steam, "Oyunlar" sayfasını herkese açık profillerde bile yalnızca oturum açana gösterir. Bu yüzden üç yol vardır, ilk uygun olanı kullanılır:

| Yol | Sonuç |
| :--- | :--- |
| Steam Web API anahtarı (`steam_api_key`) | Listenin tamamı |
| Panelde bağlı bir Steam hesabı | Listenin tamamı |
| Yalnızca profil adresi | Açık sayfalarda geçen oyunlar: en çok oynananlar, rozetler, ekran görüntüleri, incelemeler |

Yalnızca profille okunduğunda, şu an ödül veren ve listede çıkmayan oyunların başarım sayfasına arka planda bakılır (yarım dakikada iki oyun). Kazanılmış bir başarım, oyunun oynandığını gösterir. Panel "200 oyundan 80 tanesi bulundu" gibi durumu açıkça yazar.

## Ücretsiz anahtar nasıl alınır
1. https://steamcommunity.com/dev/apikey adresinde Steam'e giriş yapın.
2. Alan adı (Domain Name) kutusuna sitenizin adını, siteniz yoksa `localhost` gibi bir ad yazın; koşulları kabul edip **Register** düğmesine basın.
3. İstenirse Steam mobil uygulamasından onaylayın.
4. 32 karakterlik anahtarı paneldeki **Web API anahtarı** kutusuna yapıştırın.

Ayrıntılı rehber (iki dilde, sorun giderme tablosuyla): `docs/wiki/Steam-API-Key.md`

Hiç alışveriş yapılmamış "kısıtlı" Steam hesaplarına anahtar verilmez. Anahtar kimseyle paylaşılmamalıdır; aynı sayfadan iptal edilebilir.

## Kod
- `dropminer/steam_profile.py`: sayfa çözümü ve `ProfileReader`.
- `dropminer/account_features.py`: `refresh_steam_library("profile")`, `check_steam_games`, `read_steam_profile_once`.
- Ayarlar: `steam_profile`, `steam_api_key` (`SDM_STEAM_PROFILE`, `SDM_STEAM_API_KEY`). İkisi de hata ayıklama dosyasında maskelenir.

> [!note] Steam'in istek sınırı
> Steam sık gelen istekleri `429` ile çevirir. Aynı anda en çok üç istek gönderilir, reddedilen istek kısa aralarla yeniden denenir. Bu istekler, Steam yayını izleyen hesabın bekleme süresini etkilemez.
