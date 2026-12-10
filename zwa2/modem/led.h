// SPDX-License-Identifier: Apache-2.0
// Status LED of the Home Assistant Connect ZWA-2: 4 x WS2812 on EUSART1 (SPI, 3.2 Mbit/s), enable pin PC3.
#ifndef ENET_MODEM_LED_H
#define ENET_MODEM_LED_H

#include <stdint.h>

void led_init(void);
// Base colour, flash colour and flash time (ms) for every telegram; set by the bridge (MP_LED).
void led_set(uint8_t r, uint8_t g, uint8_t b, uint8_t fr, uint8_t fg, uint8_t fb, uint16_t flash_ms);
// A telegram was received or sent: flash.
void led_flash(void);
// No message from the bridge for a while: red blinking; cleared by the next led_set().
void led_host_lost(void);
// Main loop: ends a flash, writes changes to the LEDs.
void led_process(uint32_t now_ms);

#endif
