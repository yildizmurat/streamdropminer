---
tags: [mimari, ozellik, drop]
updated: 2026-12-29
---

# Birden Çok Oyun

← [[00 - Ana Sayfa (MOC)]] · [[Proje Mimarisi]]

Bir hesapta farklı oyunların ödüllerini birlikte ilerletme: **Ayarlar → Genel → Aynı anda birden çok oyun** (`multi_game`).

| Seçenek | Ne yapar |
| :--- | :--- |
| `off` | Bir oyun bitince sıradakine geçilir (varsayılan) |
| `turns` | Her oyun `multi_game_minutes` dakika izlenir, sonra sıradakine geçilir |
| `two` | Başka bir oyunun kanalı da açılır; sayılmıyorsa `turns` gibi çalışır |

> [!warning] Platform kuralı
> Twitch ve Kick, hesap başına aynı anda tek yayını ödüle sayar. Aynı anda ilerlemenin kesin yolu ek hesap ya da platformdur; her hesaba ayrı IP de verilebilir: [[Hesap Başına Proxy ve VPN]].

## İki kanal nasıl ölçülür
1. İkinci kanal açılınca bütün ödüllerin dakikaları kaydedilir.
2. 20 dakika sonra kampanyalar yeniden okunur ve oyunların aldığı dakikalar toplanır.
3. Toplam, geçen sürenin en az `1,4` katıysa iki yayın da sayılıyordur; saatte bir yeniden bakılır.
4. Üst üste iki ölçümde değilse ikinci kanal kapanır, sonuç `one_stream.json` içinde bir hafta saklanır ve oyunlar sırayla izlenir. Ayar yeniden seçilince ölçüm baştan yapılır.
5. Ana kanalın ilerlemesi durur ve dakikalar ikinci oyuna yazılırsa beklenmeden ikinci kanal kapatılır; ana kanal suçlanmaz.

## Sırayla izleme
- Sırasını en eski savan oyun öne gelir; hesabın elle dizilmiş sırası bu sırada geçerli değildir.
- Bitmesine 10 dakika kalan ya da ara verilirse yetişmeyecek ödül bırakılmaz.
- Başka oyunun yayıncısı canlı değilse kalınır, 5 dakikada bir yeniden bakılır.
- Elle seçilen kampanya ve kuyruktan izlenen kanal bırakılmaz. Elle seçim yüzünden sıra beklerken panelde ve [[Hata Denetimi]] sonucunda bu yazar.

## Kod
- `dropminer/multi_game.py` (`MultiGame`): sıra, ikinci kanal ve ölçüm.
- `can_watch_two()`: Twitch ve Kick (WebSocket modu) `True` döner.
- Kick'in ikinci kanalı, aynı oturumu kullanan ayrı bir bağlantıdır (`KickProvider._twin`).
- `tests/test_multi_game.py`

## Durum
Gerçek Twitch hesabıyla ölçüldü (29.12.2026): 13 dakikada oyunlardan birine 12, öbürüne 2 dakika yazıldı. **Twitch tek yayını sayıyor**; program ikinci kanalı kendisi kapatıp sırayla izlemeye geçti. Kick'te iki kanal ve sırayla izlemenin kendisi gerçek hesapla henüz görülmedi.
