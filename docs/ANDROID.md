# Android-Emulator auf Frametide OS

Der **Android-Emulator** aus dem App Store (Entwicklung → „Android-Emulator“) startet Android 13
mit Google APIs in einem Container. Er nutzt das Docker-Image von
[HQarroum/docker-android](https://github.com/HQarroum/docker-android) (MIT-Lizenz) und läuft
über Podman – ohne Root-Rechte und ohne Docker-Gruppe. Den Bildschirm zeigt
[scrcpy](https://github.com/Genymobile/scrcpy) als normales Fenster auf dem Desktop.

## Voraussetzungen

- Virtualisierung im BIOS/UEFI eingeschaltet (**Intel VT-x** bzw. **AMD-V/SVM**). Ohne sie
  meldet der Store das schon vor der Installation.
- Rund **6 GB** freier Speicher (2,7 GB Download).
- Der Emulator bekommt ein Viertel des Arbeitsspeichers (2–8 GB) und die Hälfte der Kerne.

## Benutzen

- **Starten:** im Store auf *Öffnen* oder im App-Menü auf *Android-Emulator*. Der erste Start
  legt das Gerät an und dauert ein bis zwei Minuten.
- **Beenden:** das kleine Android-Emulator-Fenster schließen. Installierte Apps und Daten
  bleiben erhalten.
- **APK installieren:** die `.apk`-Datei ins Android-Fenster ziehen oder
  `adb install app.apk`.
- **Android Studio / adb:** der Emulator erscheint automatisch als `emulator-5554`; sonst
  `adb connect 127.0.0.1:5555`. adb ist nur von diesem PC aus erreichbar.
- **Aktualisieren:** bei jedem Start wird geprüft, ob es ein neueres Image gibt.
- **Entfernen:** im Store auf *Entfernen*. Das löscht das Gerät samt Apps und gibt den
  Speicher frei.

## Wenn etwas hakt

```bash
podman logs ft-android      # Ausgabe des Emulators
podman ps -a                # läuft der Container?
adb devices                 # sieht adb das Gerät?
```

Kein Google Play Store: das Image enthält die Google APIs, aber nicht den Play Store. Apps
kommen per APK oder direkt aus Android Studio.
