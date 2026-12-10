// Interim firmware for the ESP32-S3 of the Home Assistant Connect ZWA-2 (env zwa2): transparent USB bridge to
// the radio chip with the command mode of the original bridge, but our own USB identity ("eNet Bridge").
// Lets us test the command mode and the eNet radio firmware on the ZG23 until the radio modem driver
// replaces the CC1101 in main.cpp; then this file goes away.
#if defined(ENET_BOARD_ZWA2)

#include <Arduino.h>

#include "zwa2_bridge.h"

static const char* kZwa2InterimVersion = "0.1.0-interim";

void setup() {
  Serial.setRxBufferSize(2048);
  Serial.begin();
  zwa2::begin(kZwa2InterimVersion, true);
}

void loop() {
  if (!zwa2::poll()) delay(1);
}

#endif
