// Home Assistant Connect ZWA-2 (ESP32-S3 USB bridge + EFR32ZG23 radio chip): command mode and
// pass-through to the radio chip. Built only for the ZWA-2 (ENET_BOARD_ZWA2).
//
// Pass-through: USB data goes 1:1 to the radio chip UART and back, the UART follows the baud rate set by the
// host. Active after "BZ" (the host then talks XMODEM to the Gecko bootloader) and, in the interim firmware,
// always. "RZ" ends it unless it is the permanent mode.
#pragma once

#if defined(ENET_BOARD_ZWA2)

#include <stdint.h>

namespace zwa2 {

// Pins of the ZWA-2 (from NabuCasa/zwave-esp-bridge, Kconfig defaults of the build for the ZWA-2).
constexpr int kPinRadioTx = 14;     // ESP32-S3 TX -> ZG23 RX (USART0 PA7)
constexpr int kPinRadioRx = 13;     // ESP32-S3 RX <- ZG23 TX (USART0 PA8)
constexpr int kPinRadioReset = 4;   // ZG23 RESETn, open drain, external pull-up (shared with the debugger)
constexpr int kPinRadioBoot = 10;   // ZG23 bootloader request (PA5), active low
constexpr uint32_t kRadioBaud = 115200;

// Call in setup() after Serial.begin(). passThroughAlways: interim firmware without our radio modem driver.
void begin(const char* version, bool passThroughAlways);

// Call in every loop(). Returns true while the bridge owns the USB port (command mode or pass-through);
// the caller must then not read from Serial.
bool poll();

bool passThrough();

}  // namespace zwa2

#endif
