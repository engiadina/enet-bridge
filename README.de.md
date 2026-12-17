# eNet-Bridge für Home Assistant

[![Release](https://img.shields.io/github/v/release/engiadina/enet-bridge)](https://github.com/engiadina/enet-bridge/releases)
[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz)
[![License](https://img.shields.io/github/license/engiadina/enet-bridge)](LICENSE)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.10%2B-blue)](https://www.home-assistant.io)

**Gira/Jung-eNet**-Funkgeräte direkt in Home Assistant nutzen – **ohne eNet Server**.
*English: [README.md](README.md)*

Ein kleines USB-Funkmodem übernimmt die Aufgaben des abgekündigten eNet Servers: Es spricht das eNet-Funkprotokoll
(KNX RF 1.1, 868 MHz), beantwortet die Server-Tasten der Sender, führt Szenen aus und meldet jeden Tastendruck und
jede Zustandsänderung an Home Assistant. Eine bestehende Anlage wird aus dem Export des eNet Servers übernommen –
**kein Gerät muss neu eingelernt werden** – oder man fängt bei null an und lernt alles aus Home Assistant ein.

![Geräteseite eines eNet-Mini-Dimmaktors in Home Assistant](docs/bilder/ha-dimmaktor.png)

## Was die Bridge kann

- **Licht, Jalousien, Sonnensensor** als Home-Assistant-Entitäten mit echter Zustandsrückmeldung;
  Geräteeinstellungen werden aus den Geräten gelesen und hineingeschrieben.
- **Sender:** jede Taste als Ereignis (kurz, lang, doppelt); Wippen schalten eNet-Lampen oder Lampen jeder anderen
  Integration (Hue, Zigbee, Matter …) mit grüner LED-Quittung.
- **Szenen** sind Home-Assistant-Szenen; eNet-Lampen bekommen sie in den Aktoren gespeichert und schalten gemeinsam
  mit einem Funktelegramm.
- **Einlernen, Entfernen, Sender programmieren** ohne eNet Server; **Nur-Mithören** zum Ausprobieren neben dem
  echten Server.
- **Reparaturen** für Geräte, die nicht antworten, oder Verknüpfungen, die nicht dorthin gehören; Firmware-Updates
  und Funkkalibrierung macht die Integration. Oberfläche auf Deutsch, Englisch, Norwegisch und Niederländisch.

**Getestet** mit Schalt- und Dimmaktoren (Mini, DALI, Zwischenstecker, REG über das Funk-Empfangsmodul),
Jalousieaktoren, Wand- und Handsendern und dem Sonnensensor, in zwei täglich genutzten Anlagen. Weitere Gerätetypen
sind aus dem Herstellerkatalog umgesetzt und als „(ungetestet)“ gekennzeichnet: **[alle Geräte](docs/DEVICES.de.md)**.
Verschlüsselte Anlagen (eNet Server 2.0 mit AES) werden nicht unterstützt.

## Hardware

- **Fertig kaufen:** busware **CUL32** (ESP32-C6 + CC1101), ohne Löten.
- **Selbst bauen:** Seeed **XIAO ESP32-C6** + CC1101-Modul, Teile ≈ 20–30 € –
  [bebilderte Bauanleitung (PDF, Englisch)](docs/build-guide.pdf).
- **Home Assistant Connect ZWA-2 umrüsten** – die Integration erledigt das in etwa einer halben Minute.

Einzelheiten: **[docs/HARDWARE.md](docs/HARDWARE.md)** (Englisch).

## Installation

Home Assistant **2026.10** oder neuer. In HACS nach **eNet Bridge** suchen, herunterladen und Home Assistant neu
starten. Danach *Einstellungen → Geräte & Dienste → Integration hinzufügen → eNet-Bridge*. Findet die Suche sie nicht,
`https://github.com/engiadina/enet-bridge` unter *⋮ → Benutzerdefinierte Repositories* (Typ *Integration*) hinzufügen.
Einrichten, Umstieg vom eNet Server, Bedienung und Fehlersuche: **[Anleitung](docs/USER-GUIDE.de.md)**.

## Über das Projekt

Unabhängiges Projekt, nicht verbunden mit Insta, Gira oder Jung und von ihnen weder unterstützt noch geprüft –
Nutzung auf eigene Verantwortung. Dank an [Magnus Nordseth](https://github.com/mnordseth) (die
[Integration für den eNet Server](https://github.com/mnordseth/enet-homeassistant), Geräteerkenntnisse, der CUL32)
und [Marnix Harderwijk](https://github.com/mrpharderwijk) (Bauanleitung). Mitmachen: [CONTRIBUTING.md](CONTRIBUTING.md).
Lizenz: [Apache 2.0](LICENSE), ausgenommen eNet-Logo und Herstellerdaten – siehe [NOTICE](NOTICE).
