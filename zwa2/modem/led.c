// SPDX-License-Identifier: Apache-2.0
// WS2812 status LED over SPI: every WS2812 bit becomes 4 SPI bits at 3.2 Mbit/s (312.5 ns each) – "1000" = 0 bit
// (~310 ns high), "1100" = 1 bit (~625 ns high). The same scheme as Nabu Casa's driver for this board
// (NabuCasa/silabs-firmware-builder, ws2812.c, Apache-2.0); written anew here without its LED manager.
#include "led.h"

#include <string.h>

#include "em_gpio.h"
#include "sl_spidrv_instances.h"

#define WS2812_NUM_LEDS 4
#define WS2812_EN_PORT gpioPortC  // supply of the LEDs
#define WS2812_EN_PIN 3
#define RESET_BYTES 20  // > 50 us low before the data
#define BUF_BYTES (RESET_BYTES + WS2812_NUM_LEDS * 3 * 4)

SL_ALIGN(4) static uint8_t buf[BUF_BYTES];
static uint8_t base[3] = {12, 12, 12};  // dim white until the bridge sets the status
static uint8_t flash_rgb[3];
static uint16_t flash_ms;
static uint8_t shown[3] = {1, 1, 1};  // differs from base: first write in led_process
static bool lost;
static volatile bool flash_req;
static bool flashing;
static uint32_t flash_until;

static void encode_byte(uint8_t v, uint8_t* out) {
  for (int i = 0; i < 4; ++i) {  // two WS2812 bits per SPI byte, MSB first
    const uint8_t hi = (v & 0x80) ? 0xC : 0x8;
    const uint8_t lo = (v & 0x40) ? 0xC : 0x8;
    out[i] = (uint8_t)(hi << 4 | lo);
    v <<= 2;
  }
}

static void write_leds(const uint8_t* rgb) {
  uint8_t* p = buf + RESET_BYTES;
  for (int n = 0; n < WS2812_NUM_LEDS; ++n) {  // order G R B
    encode_byte(rgb[1], p);
    encode_byte(rgb[0], p + 4);
    encode_byte(rgb[2], p + 8);
    p += 12;
  }
  SPIDRV_MTransmitB(sl_spidrv_eusart_ws2812_handle, buf, BUF_BYTES);  // ~170 us
  memcpy(shown, rgb, 3);
}

void led_init(void) {
  memset(buf, 0, sizeof(buf));
  GPIO_PinModeSet(WS2812_EN_PORT, WS2812_EN_PIN, gpioModePushPull, 1);
}

void led_set(uint8_t r, uint8_t g, uint8_t b, uint8_t fr, uint8_t fg, uint8_t fb, uint16_t ms) {
  base[0] = r;
  base[1] = g;
  base[2] = b;
  flash_rgb[0] = fr;
  flash_rgb[1] = fg;
  flash_rgb[2] = fb;
  flash_ms = ms;
  lost = false;
}

void led_flash(void) {
  if (flash_ms) flash_req = true;
}

void led_host_lost(void) {
  lost = true;
}

void led_process(uint32_t now_ms) {
  static const uint8_t red[3] = {40, 0, 0}, dark[3] = {0, 0, 0};
  if (flash_req) {
    flash_req = false;
    flashing = true;
    flash_until = now_ms + flash_ms;
  }
  if (flashing && (int32_t)(now_ms - flash_until) >= 0) flashing = false;
  // bridge silent: red blinking (steady red is the bridge's "no configuration from Home Assistant")
  const uint8_t* want = lost ? ((now_ms / 500) & 1 ? red : dark) : flashing ? flash_rgb : base;
  if (memcmp(want, shown, 3) != 0) write_leds(want);
}
