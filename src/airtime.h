// Transmit time budget: the 868.0–868.6 MHz band (ETSI EN 300 220) allows a duty cycle of 1 % – at most 36 s of
// transmit time per hour. eNet devices keep to it (a DIN-rail actuator answered only every 2.5–3.3 s once its
// budget was used up, office 2026-12-14); the bridge sent 46 s in one hour while pairing and checking links.
// Platform independent (host tests).
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace enet {

// Air time of one KNX-RF telegram (frame without CRCs, len = L field + 1) as sent by the bridge: 9 bytes preamble,
// sync, Manchester coded frame with block CRCs at 32.768 kchip/s. The ZWA-2 modem adds a similar preamble.
inline uint32_t airtimeUs(size_t len) {
  if (len < 10) return 0;
  size_t blocks = 1 + (len - 10 + 15) / 16;
  size_t chipBytes = 9 + 3 + 2 * (len + 2 * blocks);
  return (uint32_t)(chipBytes * 8 * 1000000ULL / 32768);
}

class AirtimeBudget {
 public:
  static constexpr uint32_t kLimitMs = 36000;     // 1 % of an hour
  static constexpr uint32_t kReserveMs = 6000;    // kept for operations (switching, scenes, key answers)
  static constexpr uint32_t kSlotMs = 60000;      // one bucket per minute, 60 buckets = sliding hour
  static constexpr size_t kSlots = 60;

  // Transmit time of the last hour in ms (the current minute counts fully).
  uint32_t usedMs(uint32_t now) {
    advance(now);
    uint64_t sum = 0;
    for (uint32_t us : slots_) sum += us;
    return (uint32_t)(sum / 1000);
  }

  // May a telegram of len bytes be sent now? Background work (status polls, reading/writing settings, link checks,
  // pairing) stops kReserveMs before the limit; operations may use the reserve.
  bool allows(uint32_t now, size_t len, bool operation) {
    uint32_t limit = operation ? kLimitMs : kLimitMs - kReserveMs;
    return usedMs(now) + airtimeUs(len) / 1000 <= limit;
  }

  void add(uint32_t now, size_t len) {
    advance(now);
    slots_[cur_] += airtimeUs(len);
  }

 private:
  void advance(uint32_t now) {
    uint32_t slot = now / kSlotMs;
    if (!started_) {
      started_ = true;
      slot_ = slot;
      return;
    }
    uint32_t steps = slot - slot_;
    if (steps > kSlots) steps = kSlots;
    for (uint32_t i = 0; i < steps; ++i) {
      cur_ = (cur_ + 1) % kSlots;
      slots_[cur_] = 0;
    }
    slot_ = slot;
  }

  uint32_t slots_[kSlots] = {};  // µs per minute
  size_t cur_ = 0;
  uint32_t slot_ = 0;
  bool started_ = false;
};

}  // namespace enet
