# Unterstützte Geräte

*English: [DEVICES.md](DEVICES.md)* · zurück zur [README](../README.de.md)

Getestet in zwei Anlagen:

| Art | Geräte |
|---|---|
| Schaltaktoren | Mini 1fach (SA1M, SA1MP – auch von Steinel als 032838, Aufdruck 5424 00 /100), Mini 2fach (SA2M), Zwischenstecker (SA1Z) |
| Dimmaktoren | Mini-Dimmer (DA1M), DALI Mini (SD1M), Steuereinheit 1–10 V Mini (5421 00) |
| Sender | Wandsender 3fach (WS3BG), Handsender 4fach (HS4); die übrigen Wand- und Handsender von Gira und Jung (1–4 Wippen, z. B. 5331, 5350–5354, Jung FM 4001–4004 M, FM.. 5001–5004 M, Steinel Handsender 2fach 032821) werden genauso programmiert |
| Jalousieaktoren | Mini (5427 00) und System-2000-Aufsatz (5491): Auf/Ab/Stopp, Position, Lamelle, Fahrzeit einmessen, Wippe eines Senders |
| Sensoren | Sonnen-/Dämmerungssensor (SF1S, Jung FM FS 1 S) |
| REG-Aktoren (Schaltaktor 8fach von einem Nutzer bestätigt, [#43](https://github.com/engiadina/enet-bridge/issues/43)) | Schaltaktor 1fach (5433 00, Jung FM AS 1 16 REG), Schaltaktor 8fach (5435 00, Jung FM AS 816 REG) im Schaltbetrieb, Dimmaktor 4fach (5431 00, Jung FM UD 420250 REG): Einlernen, Schalten, Dimmen, Rückmeldung bei Bedienung am Aktor |

REG-Aktoren erreicht die Bridge per Funk über das eNet Funk-Empfangsmodul REG (5452 00) an ihrer Busleitung – wie
beim eNet Server. Eine Leitung von der Bridge zum Bus ist nicht nötig. Das Einlernen geht wie bei anderen Aktoren
(Programmiertaste des Kanals); REG-Aktoren antworten langsamer, weil sie die Funk-Sendezeit von 1 % selbst
einhalten. Eine direkte Anbindung der Bridge an den REG-Bus ist geplant, aber noch nicht terminiert; bis dahin
brauchen REG-Aktoren das Funk-Empfangsmodul.

**Aus dem Herstellerkatalog umgesetzt, am Gerät noch nicht getestet** – in Home Assistant mit „(ungetestet)“
im Modellnamen. Wer eines davon hat: Bitte melden, ob es funktioniert (am besten als Issue mit der Datei aus
„Diagnosedaten herunterladen“):

| Art | Geräte | In Home Assistant |
|---|---|---|
| Weitere Jalousieaktoren (gleicher Kanaltyp wie der getestete Mini 5427 00) | REG 1fach (5437 00) und 4fach (5435 00 im Jalousiebetrieb) | Rollladen: Auf/Ab/Stopp, Position, Lamelle |
| Energiesensoren | Mini (5471 00), Zwischenstecker (5472 02), REG 4fach (5473 00) | Spannung, Strom, Wirk-/Blind-/Scheinleistung, Energie (Energie-Dashboard) |
| Bewegungsmelder | Jung FMDW360WW | Bewegung, Helligkeit |
| Repeater | Zwischenstecker (5321 02) | Signal, letzte Meldung |
| REG-Dimmmodul | 5430 00 | wie der Mini-Dimmer |
| Weitere Dimmaktoren (gleicher Kanaltyp wie der getestete Mini-Dimmer) | System-2000-Schalt-/Dimmaufsatz (5490) | dimmbares Licht |
| Universalsender | 2fach Mini (5453 00) – nur Betriebsart Wippe | Wippe als Ereignis |
| Steinel-Bewegungsmelder mit Lichtausgang | sensIQ eNet (Steinel 0204xx, z. B. 020415 inox), XLED PRO eNet (Square/Wide) – XLED PRO und sensIQ v2: Einlernen braucht die Produktnummer eines echten Geräts (bitte melden), Import aus einem Server-Export geht | Licht (XLED PRO: Haupt- und Grundlicht), Bewegung, Helligkeit |
| Bedienaufsätze | Memory (5492, 5493) und Standard (5494, 5495) auf System-3000-Schalt-, Schalt-2fach-, Dimm- oder Jalousieeinsatz | Licht oder Rollladen je nach Einsatz, Wippe als Ereignis |

Gerätedefinitionen (Parameter) für alle 45 eNet-Gerätetypen des Katalogs sind enthalten. Verschlüsselte Anlagen
(eNet Server 2.0 mit AES) werden nicht unterstützt.
