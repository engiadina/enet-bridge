// SPDX-License-Identifier: Apache-2.0
// Arduino pin variant for the ESP32-S3 of the Home Assistant Connect ZWA-2.
// USB identity like the original bridge firmware: Espressif VID, TinyUSB default PID 0x4001; the product text
// (build flag USB_PRODUCT) tells it apart. Radio chip pins: src/zwa2_bridge.h.
#ifndef Pins_Arduino_h
#define Pins_Arduino_h

#include <stdint.h>

#include "soc/soc_caps.h"

#define USB_VID 0x303a
#define USB_PID 0x4001

// Default console UART0 of the ESP32-S3 (not used on the ZWA-2)
static const uint8_t TX = 43;
static const uint8_t RX = 44;

// Defaults required by the Arduino libraries; not wired on the ZWA-2
static const uint8_t SDA = 8;
static const uint8_t SCL = 9;
static const uint8_t SS = 34;
static const uint8_t MOSI = 35;
static const uint8_t MISO = 37;
static const uint8_t SCK = 36;

#endif /* Pins_Arduino_h */
