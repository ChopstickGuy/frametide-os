# Fortnite auf Frametide OS

Seit dem 2. Dezember 2026 läuft Fortnite als **Beta** unter Linux – über Proton und Epics neues
**Easy Anti-Cheat Linux v2** (kein Kernel-Treiber, nur ein Dienst, der während des Spiels läuft).
Frametide OS bringt die nötigen System-Einstellungen schon mit; du musst nur das BIOS prüfen und den
Launcher installieren.

## 1. Im BIOS/UEFI (einmalig)

- **Secure Boot** einschalten (Standard-Schlüssel / „Windows UEFI-Modus“, keine eigenen Schlüssel).
- **TPM 2.0** einschalten – heißt je nach Hersteller *fTPM* (AMD), *PTT* (Intel) oder *Security Device*.
- **IOMMU** bzw. **VT-d** (Intel) / **AMD-Vi** einschalten, falls es dort eine Option gibt.

Frametide startet mit Secure Boot ohne Umwege (signierte shim, GRUB und Kernel).

## 2. Epic Games Launcher installieren

App Store → **Gaming** → **Epic Games Launcher** → Installieren. Anmelden, Fortnite aus der
Bibliothek installieren. Beim ersten Start fragt der Launcher, ob er den Anti-Cheat-Dienst einrichten
darf – zustimmen.

## Was Frametide dafür einstellt

| Voraussetzung | Erfüllt durch |
|---|---|
| Secure Boot, signierter Kernel | signierte shim/GRUB von Microsoft/Canonical, Ubuntu-Kernel |
| Measured Boot | das signierte Ubuntu-GRUB misst in den TPM |
| IOMMU an, kein Passthrough | Kernel-Standard + `iommu.passthrough=0` |
| Kernel-Lockdown „integrity“ | `lockdown=integrity` (automatisch, sobald Secure Boot an ist) |
| kexec aus | `sysctl.kernel.kexec_load_disabled=1` |
| BPF-LSM aktiv | `lsm=…,bpf` |

Die Parameter stehen in `/etc/default/grub.d/92-frametide-anticheat.cfg`. Wurde Secure Boot erst
nachträglich eingeschaltet, einmal `sudo update-grub` ausführen und neu starten.

## Gut zu wissen

- **Beta:** Turniere/Competitive gehen unter Linux noch nicht.
- **Steam Deck / Handhelds mit SteamOS** werden von Epic noch nicht unterstützt.
- **Selbst signierte Treiber** (DKMS-Module mit MOK-Schlüssel, z. B. Lüfter-Treiber) erkennt Epic
  möglicherweise nicht an. Die NVIDIA-Treiber von Frametide sind von Canonical signiert und
  sollten passen.
- Fehlt eine Voraussetzung, zeigt Fortnite nur eine Fehlermeldung – es gibt **keinen Bann**.
