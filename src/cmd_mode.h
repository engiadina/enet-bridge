// Command mode of the USB bridge on the Home Assistant Connect ZWA-2, compatible with the bridge firmware
// of Nabu Casa (NabuCasa/zwave-esp-bridge), so the same tools work with our firmware
// (universal-silabs-flasher, Z-Wave JS, the web flasher of the Open Home Foundation).
//
// Trigger: the host sets the baud rates 150, 300 and 600 in this order within 5 s (other baud rates in between
// are ignored). The bridge then answers "cmd> " and accepts one command:
//   I        info (bridge name and version), stays in command mode
//   BZ / BE  radio chip (ZG23) into its Gecko bootloader / ESP32-S3 into its ROM bootloader
//   RZ / RE  reset the radio chip / restart the ESP32-S3
//   X        leave command mode
// Any other input leaves command mode. Letters are accepted in upper and lower case.
//
// Platform-independent (host tests: pio test -e native); the hardware side is in zwa2_bridge.cpp.
#pragma once

#include <stdint.h>

namespace cmdmode {

enum class Action : uint8_t {
  None,           // nothing to do
  Prompt,         // command mode entered: send "cmd> "
  Info,           // send bridge name and version
  RadioBootloader,
  EspBootloader,
  RadioReset,
  EspRestart,
  Exit,           // left command mode by "X"
  Unknown,        // left command mode by an unknown command
};

class CommandMode {
 public:
  static constexpr uint32_t kTriggerBauds[3] = {150, 300, 600};
  static constexpr uint32_t kTriggerTimeoutMs = 5000;

  // Every line coding change of the host (baud rate set on the USB CDC port).
  Action onLineCoding(uint32_t baud, uint32_t nowMs) {
    if (stage_ > 0 && (uint32_t)(nowMs - startMs_) > kTriggerTimeoutMs) stage_ = 0;
    if (baud != kTriggerBauds[stage_]) return Action::None;
    if (stage_ == 0) startMs_ = nowMs;
    if (++stage_ < sizeof(kTriggerBauds) / sizeof(kTriggerBauds[0])) return Action::None;
    stage_ = 0;
    active_ = true;
    pending_ = 0;
    return Action::Prompt;
  }

  bool active() const { return active_; }

  // One byte from the host while command mode is active.
  Action onByte(uint8_t c) {
    if (!active_) return Action::None;
    c = upper(c);
    if (pending_ == 0) {
      switch (c) {
        case 'I':
          return Action::Info;
        case 'B':
        case 'R':
          pending_ = c;
          return Action::None;
        case 'X':
          active_ = false;
          return Action::Exit;
        default:
          active_ = false;
          return Action::Unknown;
      }
    }
    const uint8_t first = pending_;
    pending_ = 0;
    active_ = false;
    if (c == 'Z') return first == 'B' ? Action::RadioBootloader : Action::RadioReset;
    if (c == 'E') return first == 'B' ? Action::EspBootloader : Action::EspRestart;
    return Action::Unknown;
  }

 private:
  static uint8_t upper(uint8_t c) { return (c >= 'a' && c <= 'z') ? (uint8_t)(c - 'a' + 'A') : c; }

  uint8_t stage_ = 0;
  uint32_t startMs_ = 0;
  bool active_ = false;
  uint8_t pending_ = 0;  // first letter of a two-letter command
};

}  // namespace cmdmode
