# User guide

How to set up and use the eNet Bridge integration. Overview, supported devices and installation:
[README](../README.md) · devices in detail: [DEVICES.md](DEVICES.md) · hardware: [HARDWARE.md](HARDWARE.md)

*Deutsch: [USER-GUIDE.de.md](USER-GUIDE.de.md)*

## Why replace the eNet Server?

<img src="bilder/tastsensor.jpg" width="300" align="right" alt="Gira System 55 eNet push-button sensor with
six scene buttons">

I have an eNet Server myself. It works very well and is nicely integrated into Home Assistant with the
[eNet integration by mnordseth](https://github.com/mnordseth/enet-homeassistant). I still had three main reasons:

1. **The eNet Server is discontinued.** What happens when mine breaks? Keeping a spare server on the shelf was
   too expensive for me.
2. **The push-button sensors.** I like the Gira System 55 switches, and we have them everywhere. To call scenes
   or special functions, the eNet push-button sensor is ideal. But its connection to Home Assistant is
   incomplete: it works through the server, but the sensor gets no feedback.
3. **Two parallel systems.** With eNet and Home Assistant you maintain both: scenes have to be changed in eNet as
   soon as they involve eNet devices, and Home Assistant devices have to be attached with automations. I wanted
   to configure and program all devices from Home Assistant.

<br clear="right">

## Features

- **Take over an existing installation** from the eNet Server export (`.iex`): devices, rooms, scenes, button
  assignments. The bridge uses the server’s domain and identity, so actuators and transmitters keep working as
  before.
- **Listen-only mode** to run the bridge next to the real eNet Server first – it receives everything and sends
  nothing. Switch over when you are ready.
- **New installation without an eNet Server**: start from scratch and pair eNet actuators and transmitters directly
  from Home Assistant – for example to use Gira/Jung eNet wall transmitters and hand-held transmitters as
  battery-powered radio buttons in Home Assistant, without ever buying an eNet Server.
- **Lights**: switching and dimming actuators as `light` entities with real state feedback (status messages of
  the actuators, status requests after commands).
- **Transmitters** (hand-held and wall transmitters): every button as an event entity – pressed / released with
  hold time, so short, long and double presses can be told apart in automations. Battery state per transmitter.
- **Transmitter configuration from Home Assistant**: per rocker “rocker” (switches/dims lights directly) or
  “two single buttons” (server buttons with green LED acknowledgement); lights per rocker – eNet actuators or
  lights/switches of any other Home Assistant integration (Hue, Zigbee, Matter …), switched and dimmed by Home
  Assistant with green LED acknowledgement from the bridge; action per button (report only, call a scene);
  “Program transmitter” writes it to the device.
- **Scenes**: the Home Assistant scene is the original. Lights that are eNet actuators get the scene stored in
  the actuator as well, so a scene switches all of them at once with a single radio telegram. Scenes called from
  a transmitter are executed by the bridge itself – also when Home Assistant is busy.
- **Pairing and removing devices** without the eNet Server (“+” on the integration, delete button on the device).
- **Device settings** (switch-on brightness, ramps, delays, load type, …) as entities, read from and written to
  the actuators.
- **Sun sensor** (Jung FM FS 1 S / Gira 5461 02): illuminance, sun protection and twilight state, scene events,
  settings; a scene of your choice for sun protection and twilight on/off.
- **Repairs**: devices that do not answer, missing scene links, unknown transmitters and unexpected links in
  the actuators (leftovers of earlier assignments, links of foreign devices) show up under *Settings → Repairs*
  – removed only after confirmation.
- Bridge firmware is installed and updated by the integration itself; the radio is calibrated automatically.
- User interface in German, English, Norwegian Bokmål and Dutch.

## Screenshots

**A rocker of a hand-held transmitter** – mode and lights chosen in Home Assistant, then “Program transmitter”:

![Rocker configuration of an eNet hand-held transmitter](bilder/ha-wippe.png)

**A Home Assistant Connect ZWA-2 as bridge** – firmware of both chips, status LED, server functions:

![Device page of a converted Home Assistant Connect ZWA-2](bilder/ha-zwa2.png)

*(German user interface; English is available as well.)*


## Setup

The setup asks where the installation comes from:

- **Take over from an eNet Server export (.iex)** – export the project in the eNet Server web interface and
  upload the file. Leave **“The eNet Server is switched off”** unticked while the server is still running: the
  bridge then starts in **listen-only** mode.
- **New installation without eNet Server** – for installations that never had a server, or after it died
  without an export. A new domain and identity are generated; put each device into learning mode and pair it
  with “+” (one device at a time). Transmitters are programmed right after pairing.
- **Existing installation file** (`anlage.json`, from `tools/iex.py`).

Then choose the bridge’s serial port. If the board has no bridge firmware yet, install it with the update entity
**“Bridge firmware”**.

A bridge plugged into another computer can be reached through [ser2net](https://github.com/cminyard/ser2net)
(raw mode): enter `socket://host:port` (or `rfc2217://host:port`) as the port. The connection is neither encrypted
nor authenticated – whoever reaches that port controls the eNet installation, so use it only in a trusted network and
limit the port to the Home Assistant host. Firmware cannot be installed over the network; flash the bridge on the
computer it is attached to.

**Setup fields**

| Field | Asked in | Meaning |
| --- | --- | --- |
| Project export (.iex) | export | The file from the eNet Server's project export (without encryption). |
| The eNet Server is switched off | export | Off (default): the bridge starts in listen-only mode and sends nothing. On: it takes over right away. |
| Installation file | existing file | Path on the Home Assistant host, e.g. `/config/enet/anlage.json`; imported once. |
| Bridge port | all three | The USB device of the bridge (`/dev/serial/by-id/…`) or `socket://host:port` / `rfc2217://host:port`. Radios of other integrations are not offered; the port is opened once to check it. |

The port can be changed later without losing anything: *⋮ → Reconfigure*.

**Configure** (the integration's *Configure* button) currently offers one dialog, **Remove device**: choose a device; the dialog lists what
else is affected (links in actuators and transmitters, scenes), and after confirming the device is reset to factory
state and removed.

**Transmitters** are assigned on their device page: per rocker the **mode** (*rocker*: switches and dims the
selected lamps directly; *single keys*: each key reports to the bridge), the lamps of each rocker (“Actuator 1”,
“Actuator 2” …, eNet actuators and Home Assistant lamps) or the action of each single key (an eNet scene, a bridge
scene, or only an event for automations). If mode or lamps change, press **“Program transmitter”** and then a key
on the transmitter; a changed action takes effect at once.

**Add device** (“+” on the integration) asks for an optional **name** and **area**, then searches for 2 minutes for a
device in learning mode.

### Switching over from the eNet Server

1. Make a full Home Assistant backup.
2. Set up the integration from the export, server still running → listen-only.
3. Watch for a few days: do all button presses arrive as events, do the light states follow? (In listen-only mode
   lights that have not been switched yet show “unknown” – the bridge does not send status requests.)
4. Prepare your automations on the new button events, but leave them **off** – otherwise they trigger twice.
5. Switch off the old automations, **unplug the eNet Server**, then switch off **“Listen only”** on the bridge.
   The bridge now queries all actuators and answers the server buttons. The scenes of the eNet Server stay
   scenes of the integration (*Settings → Devices & services → eNet Bridge → eNet scenes*), see **Scenes** below.
6. Remove the old eNet integration (if you used one) and, if you like, rename the new light and scene entities to
   the old entity IDs so that dashboards and automations keep working. To edit a scene in Home Assistant's scene
   editor, create it there once as a Home Assistant scene with the same lights.
7. Switch on the new automations and test every button and scene.

Until step 6 you can go back at any time: switch the server on again and “Listen only” on.

## Using it

**Buttons.** A rocker that switches lights directly reports the event types `links_gedrueckt` /
`links_losgelassen` / `rechts_gedrueckt` / `rechts_losgelassen` (shown as “Left pressed”, “Left released”, …), a
single button `gedrueckt` / `losgelassen` (pressed / released). The release event carries `hold_ms`, e.g. a long
press:

```yaml
triggers:
  - trigger: state
    entity_id: event.hallway_rocker_1_button_2
    not_from: [unavailable, unknown]
conditions:
  - condition: template
    value_template: >-
      {{ trigger.to_state.attributes.event_type == 'losgelassen'
         and trigger.to_state.attributes.hold_ms | int(0) >= 1000 }}
```

Only buttons that ask for an answer get the green LED: single buttons (the bridge answers) and rockers linked to
actuators (the actuator answers). A rocker without lights sends its value without asking – no LED. “Program transmitter” writes every rocker of the
transmitter, also those without lights, so each rocker reports its presses as an event. For HA-only
buttons with LED, set the rocker to **two single buttons** with action **“Report only”** and press
**“Program transmitter”** (then press a button on the transmitter to wake it up). The integration installs the
blueprint **“eNet Bridge – transmitter single keys”** (short/long press per key) under
`blueprints/automation/enet_bridge/`.

**Rocker with Home Assistant lights.** A rocker can also switch and dim lights of other integrations: choose them
as “Actuator 1”, “Actuator 2” … on the transmitter's device page (the next field appears once the previous one is set). Left button = on /
brighter, right button = off / darker; hold to dim. Adding the first or removing the last HA light reprograms the
transmitter; changing which HA lights are used takes effect immediately. The bridge acknowledges the rocker (green
LED) only while no eNet Server is running; Home Assistant switches the lights either way.

**Scenes.** Create and edit them as normal Home Assistant scenes. eNet lights in a scene get the scene values
stored in the actuators (they restart briefly while being programmed – lights flicker once). Assign a scene to a
single button via its action select.

The scenes of an eNet Server export (and those made with `enet_bridge.szene_anlegen`) are scene entities of the
integration: they can be called, but not edited in the scene editor. They are not turned into Home Assistant scenes
automatically: that would mean writing your `scenes.yaml`, and an integration must not change your configuration
files (a requirement for HACS). Up to version 0.18.0 the integration did convert them; scenes converted then stay as
they are.

To turn one into a Home Assistant scene yourself: call the action `enet_bridge.szene_als_yaml` (*Developer tools →
Actions*, optionally with the scene entities; empty = all, including the scenes of the export). It reads the values
from the actuators and returns each scene as YAML. In *Settings → Automations & scenes → Scenes → Add scene → ⋮ →
Edit in YAML*, paste it and save without changing name, lights or values: the new scene takes over the eNet scene
stored in the actuators (no radio traffic, buttons linked to it keep working), and the integration's scene entity
goes. If you change something before saving, the new scene gets its own eNet part and the old one stays.

**Pairing.** “+” on the integration → *Add device* → put the device into learn mode (Mini actuators: press the
button on the device for 4 s). **Removing:** delete the device in Home Assistant; it is reset to factory state.

**Operating mode switch on “PC”.** Actuators with an operating mode switch (Mini switching, dimming and blind
actuators, 1–10 V/DALI control units, DIN-rail dimming actuator 4-gang, universal transmitter; on the motion
detector the Time and Lux dials) must be set to *PC*, exactly as with the eNet Server. Only then do the settings
from Home Assistant apply (operating mode, minimum brightness, travel times, special functions); in the other
positions the device uses what is set on it. Turning the switch away from *PC* resets the parameters to factory
settings. Devices that ran with the eNet Server are usually on *PC* already.

**Actions** (*Developer tools → Actions*, or in automations and scripts):

| Action | What it does | Fields |
| --- | --- | --- |
| `enet_bridge.geraet_einlernen` | Pair a device: put it into learning mode within 2 minutes | `name` (optional) |
| `enet_bridge.geraet_entfernen` | Reset a device to factory state and remove it from the installation | `device_id` |
| `enet_bridge.sender_programmieren` | Program a hand-held or wall sender again (press a key on it) | `device_id` |
| `enet_bridge.verknuepfungen_lesen` | Read and rate the link tables of actuators (returns a response) | `device_id` (optional, several; none = all) |
| `enet_bridge.szene_anlegen` | Create an eNet scene in the actuators from lamps | `name`, `entity_id` (lights), `lernen` (store the current states, default on) |
| `enet_bridge.szene_als_yaml` | Return eNet scenes as YAML for the scene editor, values read from the actuators (returns a response) | `entity_id` (optional, scenes; none = all) |
| `enet_bridge.szene_loeschen` | Delete an eNet scene from the actuators | `entity_id` (scene) |
| `enet_bridge.release` / `enet_bridge.reconnect` | Free / reopen the serial port, e.g. to flash the bridge with another tool | – |

Actions that need the radio fail with a message if no installation is loaded or the bridge does not answer.

## Troubleshooting

- **“Radio module” off:** wiring or 3.3 V supply of the CC1101.
- **A device never reports / “does not answer” under Repairs:** look at its “Signal” sensor; below ≈ −90 dBm move
  the bridge or antenna, check the antenna connection ([HARDWARE.md](HARDWARE.md#antenna-connection)).
- **“Real eNet server active”:** the bridge hears the original server – both answer the server buttons. Switch
  the server off.
- **Buttons trigger twice after switching over:** old and new automations are both on.
- **A lamp reacts to buttons it should not** (e.g. dims on release): call `enet_bridge.verknuepfungen_lesen`
  for it and look under Repairs for unexpected links.
- **A setting from Home Assistant has no effect** (minimum brightness, operating mode, travel times): check that
  the operating mode switch on the device is on *PC*.
- Logs: *Settings → System → Logs*, filter `enet_bridge`.

### Reporting a problem

Please open an [issue](https://github.com/engiadina/enet-bridge/issues/new/choose) and attach two files:

1. **Diagnostics:** *Settings → Devices & services → eNet Bridge → ⋮ → Download diagnostics*. Contains versions,
   your installation (devices, rocker assignments, scenes), link check results, states and the last 300
   messages between Home Assistant and the bridge. The domain, all serial numbers, names, rooms and entity IDs
   are replaced by placeholders (SN1, Name1 …) – they would allow others to address your devices by radio.
2. **Debug log:** *⋮ → Enable debug logging*, reproduce the problem, then *⋮ → Disable debug logging* – Home
   Assistant downloads the log file.

**Unknown device type** (pairing says “unknown type”): attach the diagnostics as well – they list the product
number the device reported, so support can be added.

## Removing the integration

1. Optional: make a Home Assistant backup – it contains the installation (devices, keys of the domain, scenes,
   assignments).
2. Devices on which *Local operation* or *Manual commissioning* is switched off: switch it on again first, or
   delete these devices in Home Assistant. Without a server or the bridge they can no longer be reset to factory
   settings at the device and cannot be paired again.
3. *Settings → Devices & services → eNet Bridge → ⋮ → Delete*.
4. If installed through HACS: remove *eNet Bridge* in HACS as well and restart Home Assistant.

What stays: the eNet devices keep their configuration – rockers linked directly to actuators keep working, everything
the bridge did (server keys, scenes, states in Home Assistant) stops. Deleting the integration does **not** reset the
devices (deleting a single device does). The installation data stays in `/config/.storage/enet_bridge_*` and the
blueprints in `/config/blueprints/automation/enet_bridge/`; delete them if you do not want to come back. If you came
from the eNet Server, you can plug it in again; devices paired later through the bridge are unknown to it.
