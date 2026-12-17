# eNet Bridge for Home Assistant

[![Release](https://img.shields.io/github/v/release/engiadina/enet-bridge)](https://github.com/engiadina/enet-bridge/releases)
[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz)
[![License](https://img.shields.io/github/license/engiadina/enet-bridge)](LICENSE)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.10%2B-blue)](https://www.home-assistant.io)

Use your **Gira / Jung eNet** radio devices directly in Home Assistant – **without the eNet Server**.
*Deutsch: [README.de.md](README.de.md)*

A small USB radio modem takes over the job of the discontinued eNet Server: it speaks the eNet radio protocol
(KNX RF 1.1, 868 MHz), answers the transmitters' server buttons, runs scenes and reports every button press and
state change to Home Assistant. Take over an existing installation from the eNet Server export – **no device has to
be paired again** – or start from scratch and pair everything from Home Assistant.

![Device page of an eNet mini dimmer in Home Assistant](docs/bilder/ha-dimmaktor.png)

## What it does

- **Lights, blinds, sun sensor** as Home Assistant entities with real state feedback; device settings read from and
  written to the devices.
- **Transmitters:** every button as an event (short, long, double press); rockers switch eNet lights or lights of
  any other integration (Hue, Zigbee, Matter …) with green LED acknowledgement.
- **Scenes** are Home Assistant scenes; eNet lights get them stored in the actuators and switch together with one
  radio telegram.
- **Pairing, removing, programming transmitters** without the eNet Server; **listen-only mode** to try it next to
  the real server first.
- **Repairs** for devices that do not answer or links that should not be there; firmware updates and radio
  calibration done by the integration. UI in German, English, Norwegian and Dutch.

**Tested** on switching and dimming actuators (Mini, DALI, intermediate plug, DIN-rail via the radio receiver
module), blind actuators, wall and hand-held transmitters and the sun sensor, in two installations used every day.
More device types are implemented from the manufacturer catalogue and marked "(untested)":
**[all devices](docs/DEVICES.md)**. Encrypted installations (eNet Server 2.0 with AES) are not supported.

## Hardware

- **Ready-made:** busware **CUL32** (ESP32-C6 + CC1101), no soldering.
- **Build it yourself:** Seeed **XIAO ESP32-C6** + CC1101 module, parts ≈ 20–30 € –
  [illustrated build guide (PDF)](docs/build-guide.pdf).
- **Convert a Home Assistant Connect ZWA-2** – the integration does it in about half a minute.

Details: **[docs/HARDWARE.md](docs/HARDWARE.md)**.

## Installation

Home Assistant **2026.10** or newer. In HACS, search for **eNet Bridge**, download it and restart Home Assistant.
Then *Settings → Devices & services → Add integration → eNet bridge*. If the search does not find it, add
`https://github.com/engiadina/enet-bridge` under *⋮ → Custom repositories* (type *Integration*).
Setup, switching over from the eNet Server, daily use and troubleshooting: **[User guide](docs/USER-GUIDE.md)**.

## About

Independent project, not affiliated with, endorsed or reviewed by Insta, Gira or Jung – use at your own risk.
Thanks to [Magnus Nordseth](https://github.com/mnordseth) (the [eNet Server integration](https://github.com/mnordseth/enet-homeassistant),
device findings, the CUL32) and [Marnix Harderwijk](https://github.com/mrpharderwijk) (build guide). Contributions:
[CONTRIBUTING.md](CONTRIBUTING.md). License: [Apache 2.0](LICENSE), except the eNet logo and the manufacturer data –
see [NOTICE](NOTICE).
