# MyTasks Android-App

**Version:** 1.3.0 (`versionCode 10`) — [GitHub Releases](https://github.com/bkemmler/MyTasks/releases)

Schlanke WebView-App für MyTasks hinter [Pangolin](https://github.com/fosrl/pangolin) mit Pangolin-SSO.

Changelog 1.3.0: nur noch Pangolin-SSO. Der Access-Token-Modus (Header-Injektion, `inject.js`) ist entfallen, weil die neue Oberfläche (uikit, Server 1.0.0) über eine WebSocket läuft, deren Handshake das WebView nicht mit eigenen Headern versehen kann. Gespeicherte Tokens werden beim ersten Start gelöscht; die gespeicherte Server-URL bleibt.

## Funktionsweise

Die App lädt die MyTasks-Oberfläche plain in einem WebView. Pangolin leitet ggf. zur Anmeldung um (bleibt im App-Fenster, auch bei fremdem Auth-Host); danach läuft die Sitzung über Cookies. Anschließend meldest du dich auf der MyTasks-Anmeldeseite mit deinem MyTasks-Konto an. Die Oberfläche nutzt eine WebSocket auf derselben Adresse; Pangolin muss sie durchreichen.

**Sicherheit:**
- Die Server-URL liegt in **EncryptedSharedPreferences** (AES256-GCM, Hardware-Masterkey)
- `allowBackup=false` — keine Daten über Device-Backups
- Keine Geheimnisse in der App, nur die Session-Cookies im WebView
- Nur HTTPS (`usesCleartextTraffic=false`, Network-Security-Config)

## Konfiguration

1. App starten → beim ersten Start öffnet sich der Konfigurationsscreen
2. Server-URL der Pangolin-Ressource eintragen (zeigt auf Port 5001 des MyTasks-Servers)
3. „Verbinden & speichern" — die App prüft nur die Erreichbarkeit. Ein 401 („noch nicht angemeldet") ist normal; nur bei Netzwerk-/TLS-Fehlern wird blockiert.
4. Pangolin-Anmeldung (Benutzer, Kennwort, MFA) im App-Fenster, danach MyTasks-Anmeldung

Sitzung abgelaufen? „Erneut versuchen" startet eine frische Anmeldung; über ⚙ oben rechts kommst du jederzeit in die Konfiguration.

## Build (Android Studio)

1. Ordner `android/` in Android Studio öffnen (**File → Open**, dann das `android`-Verzeichnis wählen)
2. Gradle-Sync abwarten
3. **Build → Build Bundle(s)/APK(s) → Build APK(s)**
4. APK liegt unter `app/build/outputs/apk/debug/app-debug.apk` und lässt sich auf das Gerät kopieren/installieren

Für einen Release-Build: **Build → Generate Signed Bundle/APK** mit eigenem Keystore.

## Projektstruktur

```
android/
├── settings.gradle.kts
├── build.gradle.kts
├── app/
│   ├── build.gradle.kts              minSdk 26, targetSdk 35
│   └── src/main/
│       ├── AndroidManifest.xml       INTERNET-Permission, HTTPS-only
│       └── java/de/mytasks/app/
│           ├── MainActivity.kt       WebView + 401-Handling
│           ├── SettingsActivity.kt   Server-URL + Verbindungstest
│           └── ConfigStore.kt        EncryptedSharedPreferences
└── gradle/wrapper/
```

## Voraussetzungen

- Android 8.0+ (minSdk 26)
- MyTasks ab Server 1.0.0 hinter Pangolin, Ressource mit SSO-Schutz auf Port 5001, WebSocket-Weiterleitung aktiv
- Gültiges TLS-Zertifikat (Let's Encrypt o. ä.) — selbstsignierte Zertifikate werden abgelehnt
