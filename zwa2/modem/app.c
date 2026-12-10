// SPDX-License-Identifier: Apache-2.0
// eNet radio modem for the EFR32ZG23 of the Home Assistant Connect ZWA-2.
//
// Radio: RAIL with the wM-Bus mode S PHY (868.3 MHz, 32.768 kchip/s Manchester, frame format A) = KNX RF /
// eNet. The hardware adds the block CRCs when transmitting and checks and removes them when receiving.
// Host link: USART0 (PA8 TX / PA7 RX, 115200 8N1) to the ESP32-S3, protocol in modem_proto.h.
//
// Main loop only (no RTOS); RAIL events set flags, the loop does all UART work.
#include <string.h>

#include "app.h"
#include "led.h"
#include "modem_proto.h"
#include "sl_iostream.h"
#include "sl_iostream_init_usart_instances.h"
#include "sl_power_manager.h"
#include "sl_rail.h"
#include "sl_rail_util_init.h"
#include "sl_sleeptimer.h"

#define FW_MAJOR 0
#define FW_MINOR 2
#define FW_PATCH 0

#define DEFAULT_POWER_DDBM 100  // +10 dBm like the CC1101 bridges; ZG23 up to +20 dBm, legal limit 25 mW ERP
#define TX_PREAMBLE_BITS 78     // like the CC1101 bridge (39 chip pairs); unit to be verified with the SDR
#define RSSI_BATCH 20           // samples per MP_RSSI message (every 100 ms)
#define TX_TIMEOUT_MS 300       // safety net if no TX completion event arrives
#define HOST_LOST_MS 5000       // no message from the bridge for this long: red LED (it asks every second)

static sl_rail_handle_t rail;
static mp_decoder dec;

// set by the RAIL event handler / sleeptimer (interrupt context)
static volatile bool rx_pending;
static volatile uint8_t err_frame, err_aborted, err_overflow;
static volatile bool tx_event;
static volatile bool tx_sent;
static volatile bool rssi_tick;

static uint32_t rx_ok, rx_error, tx_count;
static uint32_t host_heard;
static int16_t power_ddbm;

enum { TX_IDLE, TX_LBT, TX_SENDING };
static uint8_t tx_state = TX_IDLE;
static uint8_t tx_frame[64];
static uint16_t tx_len;
static int8_t tx_lbt_dbm;
static uint8_t tx_max_wait_ms;
static bool tx_busy_overrun;
static uint32_t tx_t0;

static int8_t rssi_buf[RSSI_BATCH];
static uint8_t rssi_n;

static sl_sleeptimer_timer_handle_t rssi_timer;

static uint32_t now_ms(void) {
  return sl_sleeptimer_tick_to_ms(sl_sleeptimer_get_tick_count());
}

static void send(uint8_t type, const uint8_t* data, size_t n) {
  uint8_t out[2 + 2 * (1 + MP_MAX_DATA + 2)];
  size_t len = mp_encode(type, data, n, out, sizeof(out));
  if (len) sl_iostream_write(sl_iostream_vcom_handle, out, len);
}

static void send_info(void) {
  const uint8_t d[4] = {MP_PROTO_VERSION, FW_MAJOR, FW_MINOR, FW_PATCH};
  send(MP_INFO, d, sizeof(d));
}

static void send_tx_done(uint8_t status) {
  send(MP_TX_DONE, &status, 1);
}

static void on_rssi_timer(sl_sleeptimer_timer_handle_t* handle, void* data) {
  (void)handle;
  (void)data;
  rssi_tick = true;
}

void app_init(void) {
  rail = sl_rail_util_get_handle(SL_RAIL_UTIL_HANDLE_INST0);
  mp_decoder_init(&dec);
  led_init();
  // The UART must keep receiving: no EM2 (EM1 still sleeps between interrupts)
  sl_power_manager_add_em_requirement(SL_POWER_MANAGER_EM1);
  sl_rail_set_tx_power_dbm(rail, DEFAULT_POWER_DDBM);
  power_ddbm = sl_rail_get_tx_power_dbm(rail);
  sl_rail_set_tx_alt_preamble_length(rail, TX_PREAMBLE_BITS);
  sl_rail_idle(rail, SL_RAIL_IDLE, true);
  sl_rail_start_rx(rail, 0, NULL);
  sl_sleeptimer_start_periodic_timer_ms(&rssi_timer, MP_RSSI_PERIOD_MS, on_rssi_timer, NULL, 0, 0);
  static const char hello[] = "enet modem";
  send(MP_LOG, (const uint8_t*)hello, sizeof(hello) - 1);
  send_info();  // announces a (re)started modem to the bridge
}

static void start_tx(void) {
  tx_event = false;  // before starting: the completion event may come quickly
  if (sl_rail_write_tx_fifo(rail, tx_frame, tx_len, true) != tx_len ||
      sl_rail_start_tx(rail, 0, SL_RAIL_TX_OPTION_ALT_PREAMBLE_LEN, NULL) != SL_RAIL_STATUS_NO_ERROR) {
    tx_state = TX_IDLE;
    send_tx_done(MP_TX_ERROR);
    return;
  }
  tx_state = TX_SENDING;
  tx_t0 = now_ms();
}

static void handle_command(const uint8_t* m, size_t n) {
  const uint8_t type = m[0];
  const uint8_t* d = m + 1;
  const size_t dl = n - 1;
  host_heard = now_ms();
  switch (type) {
    case MP_LED:
      if (dl >= 7) led_set(d[0], d[1], d[2], d[3], d[4], d[5], (uint16_t)(d[6] * 10u));
      break;
    case MP_HELLO:
      send_info();
      break;
    case MP_TX:
      if (tx_state != TX_IDLE) {
        send_tx_done(MP_TX_ERROR);
        break;
      }
      if (dl < 2 + 2 || dl - 2 > sizeof(tx_frame)) {
        send_tx_done(MP_TX_BAD_LEN);
        break;
      }
      tx_lbt_dbm = (int8_t)d[0];
      tx_max_wait_ms = d[1];
      tx_len = (uint16_t)(dl - 2);
      memcpy(tx_frame, d + 2, tx_len);
      tx_busy_overrun = false;
      tx_t0 = now_ms();
      tx_state = TX_LBT;
      break;
    case MP_SET_POWER: {
      uint8_t ack[4] = {MP_SET_POWER, 1, 0, 0};
      if (dl >= 2) {
        sl_rail_status_t s = sl_rail_set_tx_power_dbm(rail, (sl_rail_tx_power_t)(int16_t)mp_get16(d));
        power_ddbm = sl_rail_get_tx_power_dbm(rail);
        ack[1] = s == SL_RAIL_STATUS_NO_ERROR ? 0 : 1;
      }
      mp_put16(ack + 2, (uint16_t)power_ddbm);
      send(MP_ACK, ack, sizeof(ack));
      break;
    }
    case MP_STATUS: {
      uint8_t r[14];
      mp_put32(r, rx_ok);
      mp_put32(r + 4, rx_error);
      mp_put32(r + 8, tx_count);
      mp_put16(r + 12, (uint16_t)power_ddbm);
      send(MP_STATUS_RESP, r, sizeof(r));
      break;
    }
    default:
      break;
  }
}

static void read_host(void) {
  uint8_t buf[64];
  size_t got = 0;
  while (sl_iostream_read(sl_iostream_vcom_handle, buf, sizeof(buf), &got) == SL_STATUS_OK && got) {
    for (size_t i = 0; i < got; ++i) {
      size_t n = mp_decode(&dec, buf[i]);
      if (n) handle_command(dec.buf, n);
    }
  }
}

static void forward_rx_packets(void) {
  sl_rail_rx_packet_info_t info;
  sl_rail_rx_packet_details_t details;
  uint8_t msg[1 + 64];
  sl_rail_rx_packet_handle_t h = sl_rail_get_rx_packet_info(rail, SL_RAIL_RX_PACKET_HANDLE_OLDEST_COMPLETE, &info);
  while (h != SL_RAIL_RX_PACKET_HANDLE_INVALID) {
    int8_t rssi = SL_RAIL_RSSI_INVALID_DBM;
    if (sl_rail_get_rx_packet_details(rail, h, &details) == SL_RAIL_STATUS_NO_ERROR) rssi = details.rssi_dbm;
    const uint16_t len = info.packet_bytes;
    bool ok = len >= 2 && len <= sizeof(msg) - 1;
    if (ok) ok = sl_rail_copy_rx_packet(rail, msg + 1, &info) == SL_RAIL_STATUS_NO_ERROR;
    sl_rail_release_rx_packet(rail, h);
    if (ok) {
      msg[0] = (uint8_t)rssi;
      send(MP_RX, msg, 1u + len);
      ++rx_ok;
      led_flash();
    } else {
      const uint8_t e[2] = {MP_RXERR_ABORTED, (uint8_t)rssi};
      send(MP_RX_ERROR, e, sizeof(e));
      ++rx_error;
    }
    h = sl_rail_get_rx_packet_info(rail, SL_RAIL_RX_PACKET_HANDLE_OLDEST_COMPLETE, &info);
  }
}

static void report_rx_errors(void) {
  static const uint8_t kinds[3] = {MP_RXERR_FRAME, MP_RXERR_ABORTED, MP_RXERR_OVERFLOW};
  volatile uint8_t* counters[3] = {&err_frame, &err_aborted, &err_overflow};
  for (int k = 0; k < 3; ++k) {
    while (*counters[k]) {
      --*counters[k];
      const uint8_t e[2] = {kinds[k], (uint8_t)SL_RAIL_RSSI_INVALID_DBM};
      send(MP_RX_ERROR, e, sizeof(e));
      ++rx_error;
    }
  }
}

static void sample_rssi(void) {
  if (!rssi_tick) return;
  rssi_tick = false;
  if (tx_state == TX_SENDING) return;  // own transmission, not the channel
  const int16_t q = sl_rail_get_rssi(rail, 0);  // quarter dBm
  if (q == SL_RAIL_RSSI_INVALID) return;
  rssi_buf[rssi_n++] = (int8_t)((q - 2) / 4);
  if (rssi_n == RSSI_BATCH) {
    send(MP_RSSI, (const uint8_t*)rssi_buf, rssi_n);
    rssi_n = 0;
  }
}

static void run_tx(void) {
  if (tx_state == TX_LBT) {
    bool start = tx_lbt_dbm == MP_LBT_OFF;
    if (!start) {
      const int16_t q = sl_rail_get_rssi(rail, 0);
      if (q != SL_RAIL_RSSI_INVALID && q / 4 <= tx_lbt_dbm) start = true;
    }
    if (!start && now_ms() - tx_t0 >= tx_max_wait_ms) {
      start = true;
      tx_busy_overrun = true;  // like the CC1101 bridge: send anyway after the wait time
    }
    if (start) start_tx();
  } else if (tx_state == TX_SENDING) {
    if (tx_event) {
      tx_state = TX_IDLE;
      if (tx_sent) {
        ++tx_count;
        led_flash();
        send_tx_done(tx_busy_overrun ? MP_TX_OK_BUSY : MP_TX_OK);
      } else {
        send_tx_done(MP_TX_ERROR);
      }
    } else if (now_ms() - tx_t0 >= TX_TIMEOUT_MS) {
      tx_state = TX_IDLE;
      sl_rail_idle(rail, SL_RAIL_IDLE_ABORT, true);
      sl_rail_start_rx(rail, 0, NULL);
      send_tx_done(MP_TX_ERROR);
    }
  }
}

void app_process_action(void) {
  read_host();
  if (rx_pending) {
    rx_pending = false;
    forward_rx_packets();
  }
  report_rx_errors();
  run_tx();
  sample_rssi();
  const uint32_t now = now_ms();
  if (now - host_heard >= HOST_LOST_MS) led_host_lost();
  led_process(now);
}

void sl_rail_util_on_event(sl_rail_handle_t h, sl_rail_events_t events) {
  if (events & SL_RAIL_EVENTS_RX_COMPLETION) {
    if (events & SL_RAIL_EVENT_RX_PACKET_RECEIVED) {
      sl_rail_hold_rx_packet(h);
      rx_pending = true;
    }
    if ((events & SL_RAIL_EVENT_RX_FRAME_ERROR) && err_frame < 255) ++err_frame;
    if ((events & SL_RAIL_EVENT_RX_PACKET_ABORTED) && err_aborted < 255) ++err_aborted;
    if ((events & SL_RAIL_EVENT_RX_FIFO_OVERFLOW) && err_overflow < 255) ++err_overflow;
  }
  if (events & SL_RAIL_EVENTS_TX_COMPLETION) {
    tx_sent = (events & SL_RAIL_EVENT_TX_PACKET_SENT) != 0;
    tx_event = true;
  }
  if (events & SL_RAIL_EVENT_CAL_NEEDED) sl_rail_calibrate(h, NULL, SL_RAIL_CAL_ALL_PENDING);
}
