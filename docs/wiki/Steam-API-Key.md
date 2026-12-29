# Free Steam Web API Key / Ücretsiz Steam Web API Anahtarı

[🇬🇧 English](#english) | [🇹🇷 Türkçe](#turkce)

---

<a id="english"></a>
## 🇬🇧 English

### What it is for
streamdropminer can fill your game list from your public Steam profile. Steam shows the full "Games" page only to signed-in visitors, so the profile address alone finds just the games that appear on your open pages (most played, badges, screenshots, reviews). With a free Web API key the app reads **all** your games. You do not need to sign in to Steam inside the app, and Chromium is not required.

### What you need
- A Steam account that is not [limited](https://help.steampowered.com/en/faqs/view/71D3-35C2-AD96-AA3A). Steam lifts the limit once at least 5 USD has been spent in the store.
- A public profile: *Steam → Profile → Edit Profile → Privacy Settings*, set both **My profile** and **Game details** to *Public*.

### Get the key
1. Open <https://steamcommunity.com/dev/apikey> in your own browser and sign in to Steam. Check that the address really starts with `steamcommunity.com`.
2. In **Domain Name**, write the name of your site. If you have none, a placeholder such as `localhost` will do.
3. Read the [terms of use](https://steamcommunity.com/dev/apiterms), tick the box and press **Register**.
4. If Steam asks for a confirmation, approve it in the Steam mobile app.
5. Copy the 32-character key shown on the page.

### Enter it in streamdropminer
**In the panel:** *Games → Add from Steam*. Write your profile address, open *Web API key for the full list*, paste the key and press *Read from profile*. Then tick the games you want and add them.

**Without a screen (`.env`):**
```ini
SDM_STEAM_PROFILE=https://steamcommunity.com/id/your-name
SDM_STEAM_API_KEY=0123456789ABCDEF0123456789ABCDEF
```
Restart the app afterwards. Values in `.env` are applied again at every start, so change them there and not in the panel. On a Raspberry Pi, `deploy/install-raspberrypi.sh` can ask for both.

### Keep it safe
- The key works like a password. Do not post it in chats, screenshots or issues.
- The app keeps it only on your device, sends it only to `api.steampowered.com` and hides it in the debug file.
- If it leaks, press **Revoke My Steam Web API Key** on the same page and register a new one.

### If it does not work
| Message | What to do |
| :--- | :--- |
| Steam did not accept the key | Copy it again without spaces, or revoke it and register a new one |
| The key has 32 letters and digits | A part of the key is missing |
| The page says you cannot register a key | The Steam account is still limited |
| Only some of the games are found | Set **Game details** to *Public* in Steam's privacy settings |

---

<a id="turkce"></a>
## 🇹🇷 Türkçe

### Ne işe yarar
streamdropminer, oyun listenizi herkese açık Steam profilinizden doldurabilir. Steam, "Oyunlar" sayfasının tamamını yalnızca oturum açana gösterir. Bu yüzden yalnızca profil adresiyle, açık sayfalarınızda geçen oyunlar bulunur (en çok oynananlar, rozetler, ekran görüntüleri, incelemeler). Ücretsiz bir Web API anahtarıyla program **bütün** oyunlarınızı okur. Programda Steam'e giriş yapmanız ve Chromium kurmanız gerekmez.

### Gerekenler
- [Kısıtlı](https://help.steampowered.com/tr/faqs/view/71D3-35C2-AD96-AA3A) olmayan bir Steam hesabı. Mağazada en az 5 ABD doları harcanınca Steam kısıtlamayı kaldırır.
- Herkese açık profil: *Steam → Profil → Profili Düzenle → Gizlilik Ayarları* bölümünde hem **Profilim** hem **Oyun detayları** *Herkese Açık* olmalı.

### Anahtarı alma
1. Kendi tarayıcınızda <https://steamcommunity.com/dev/apikey> adresini açıp Steam'e giriş yapın. Adresin gerçekten `steamcommunity.com` ile başladığına bakın.
2. **Domain Name** (alan adı) kutusuna sitenizin adını yazın. Siteniz yoksa `localhost` gibi bir ad yeterlidir.
3. [Kullanım koşullarını](https://steamcommunity.com/dev/apiterms) okuyup kutuyu işaretleyin ve **Register** (Kaydet) düğmesine basın.
4. Steam onay isterse Steam mobil uygulamasından onaylayın.
5. Sayfada görünen 32 karakterlik anahtarı kopyalayın.

### streamdropminer'a yazma
**Panelden:** *Oyunlar → Steam'den ekle*. Profil adresinizi yazın, *Bütün oyunlar için Web API anahtarı* bölümünü açıp anahtarı yapıştırın ve *Profilden oku* düğmesine basın. Ardından istediğiniz oyunları işaretleyip ekleyin.

**Ekransız cihazda (`.env`):**
```ini
SDM_STEAM_PROFILE=https://steamcommunity.com/id/kullanici-adi
SDM_STEAM_API_KEY=0123456789ABCDEF0123456789ABCDEF
```
Sonra programı yeniden başlatın. `.env` içindeki değerler her açılışta yeniden uygulanır; değiştirecekseniz panelden değil oradan değiştirin. Raspberry Pi'de `deploy/install-raspberrypi.sh` ikisini de sorabilir.

### Güvenlik
- Anahtar şifre gibidir. Sohbetlerde, ekran görüntülerinde veya hata bildirimlerinde paylaşmayın.
- Program anahtarı yalnızca cihazınızda saklar, yalnızca `api.steampowered.com` adresine gönderir ve hata ayıklama dosyasında gizler.
- Anahtar sızarsa aynı sayfadaki **Revoke My Steam Web API Key** düğmesiyle iptal edip yenisini alın.

### Çalışmazsa
| İleti | Yapılacak |
| :--- | :--- |
| Steam, Web API anahtarını kabul etmedi | Anahtarı boşluksuz yeniden kopyalayın ya da iptal edip yenisini alın |
| Anahtar 32 harf ve rakamdan oluşur | Anahtarın bir bölümü eksik |
| Sayfa anahtar alamayacağınızı söylüyor | Steam hesabı hâlâ kısıtlı |
| Oyunların yalnızca bir bölümü bulunuyor | Steam gizlilik ayarlarında **Oyun detayları** seçeneğini *Herkese Açık* yapın |
