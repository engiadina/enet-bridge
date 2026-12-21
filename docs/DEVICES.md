# Supported devices

*Deutsch: [DEVICES.de.md](DEVICES.de.md)* · back to the [README](../README.md)

Tested in two installations:

| Type | Devices |
|---|---|
| Switching actuators | Mini 1-gang (SA1M, SA1MP – also sold by Steinel as 032838, labelled 5424 00 /100), Mini 2-gang (SA2M), intermediate plug (SA1Z) |
| Dimming actuators | Mini dimmer (DA1M), DALI Mini (SD1M), 1–10 V control unit Mini (5421 00) |
| Transmitters | Wall transmitter 3-gang (WS3BG), hand-held transmitter 4-gang (HS4); the other Gira and Jung wall and hand-held transmitters (1–4 rockers, e.g. 5331, 5350–5354, Jung FM 4001–4004 M, FM.. 5001–5004 M, Steinel hand-held transmitter 2-gang 032821) are programmed the same way |
| Blind/shutter actuators | Mini (5427 00) and System 2000 insert (5491): up/down/stop, position, slats, travel time measurement, rocker of a transmitter |
| Sensors | Sun/twilight sensor (SF1S, Jung FM FS 1 S) |
| DIN-rail actuators (switching actuator 8-gang confirmed by a user, [#43](https://github.com/engiadina/enet-bridge/issues/43)) | Switching actuator 1-gang (5433 00, Jung FM AS 1 16 REG), switching actuator 8-gang (5435 00, Jung FM AS 816 REG) in switching mode, dimming actuator 4-gang (5431 00, Jung FM UD 420250 REG): pairing, switching, dimming, status after local operation |

DIN-rail actuators are reached by radio through the eNet radio receiver module DIN-rail (5452 00) on their bus
line, as with the eNet server. The bridge needs no wired connection to the bus. Pairing works as for other
actuators (programming button of the channel); DIN-rail actuators answer more slowly, as they keep to the 1 % radio
duty cycle themselves. A direct wired connection of the bridge to the DIN-rail bus is planned, but not scheduled;
until then, DIN-rail actuators need the radio receiver module.

**Implemented from the manufacturer catalogue, not yet tested on a device** – shown in Home Assistant with
"(untested)" in the model name. If you have one of these, please report whether it works (an issue with the
"Download diagnostics" file helps most):

| Type | Devices | In Home Assistant |
|---|---|---|
| Other blind/shutter actuators (same channel type as the tested Mini 5427 00) | DIN-rail 1-gang (5437 00) and 4-gang (5435 00 in blind mode) | cover: up/down/stop, position, slats |
| Energy sensors | Mini (5471 00), intermediate plug (5472 02), DIN-rail 4-gang (5473 00) | voltage, current, active/reactive/apparent power, energy (energy dashboard) |
| Motion detector | Jung FMDW360WW | motion, illuminance |
| Repeater | intermediate plug (5321 02) | signal, last message |
| DIN-rail dimming module | 5430 00 | like the Mini dimmer |
| Other dimming actuators (same channel type as the tested Mini dimmer) | System 2000 switching/dimming top unit (5490) | dimmable light |
| Universal transmitter | 2-gang Mini (5453 00) – rocker mode only | rocker as event |
| Steinel motion detectors with light output | sensIQ eNet (Steinel 0204xx, e.g. 020415 inox), XLED PRO eNet (Square/Wide) – XLED PRO and sensIQ v2: pairing needs the product number of a real device (please report it), import from a server export works | light (XLED PRO: main and base light), motion, illuminance |
| Operating top units | Memory (5492, 5493) and standard (5494, 5495) on a System 3000 switching, 2-gang switching, dimming or blind insert | light or cover depending on the insert, rocker as event |

Device definitions (parameters) for all 45 eNet device types of the catalogue are included. Encrypted
installations (eNet Server 2.0 with AES) are not supported.
