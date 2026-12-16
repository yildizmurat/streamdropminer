# streamdropminer Android Uygulaması

Kotlin + Jetpack Compose (Material 3) ile yazılmış yerel Android eşlikçi uygulaması.

## Özellikler
- **PC, Raspberry Pi veya Termux kontrolü:** Canlı kota/tasarruf, aktif yayınlar, Başlat/Durdur, aktif kampanyalar ve tek tıkla ödül alma (Claim).
- **Uygulama içi tarayıcıyla giriş & aktarım:** Twitch, Kick, CHZZK, SOOP, Steam ve YouTube'a telefonunuzdan giriş yapıp oturum çerezlerini tek dokunuşla Raspberry Pi sunucunuza gönderin.
- **Arka plan bildirimleri (`WorkManager`):** Yeni drop kazanıldığında veya bir platformun oturumu düştüğünde Android bildirimi gösterir.
- **Tam Web Paneli sekmesi:** Gelişmiş ayarlara, öncelik listelerine ve canlı günlüklere doğrudan ulaşım.

## APK Derleme
1. Bu `android/` klasörünü **Android Studio** (Ladybug / JDK 17+) ile açın ve **Build → Build Bundle(s) / APK(s) → Build APK(s)** seçin.
2. Veya komut satırından Gradle 8.9+ ve Android SDK (API 35) kuruluysa:
   ```bash
   cd android
   gradle assembleDebug
   ```
   Üretilen APK: `android/app/build/outputs/apk/debug/app-debug.apk`
3. Android Studio kurmak istemiyorsanız repoyu GitHub'a yükleyip `.github/workflows/build-android.yml` iş akışıyla bulutta otomatik APK derleyebilirsiniz.

## APK Kurmadan Hemen Kullanım (PWA & Termux)
- **PWA (Ana Ekrana Ekle):** Android Chrome'da `http://<PC-veya-Pi-IP>:8765` adresini açıp **Menü → Ana ekrana ekle** deyin; uygulama gibi tam ekran açılır.
- **Doğrudan telefonda çalıştırma (Termux):** `deploy/install-termux.sh` betiğini Termux'ta çalıştırın.
