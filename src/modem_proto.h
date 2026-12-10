/* Radio modem protocol between the bridge (ESP32-S3) and the radio chip (EFR32ZG23) of the Home Assistant
 * Connect ZWA-2, over UART (115200 8N1). Shared by both sides: C99, header-only, no platform dependencies
 * (host tests: pio test -e native; the ZG23 firmware gets a copy of this file at build time).
 *
 * Framing (HDLC-like): 0x7E | escaped(type, data..., crc_lo, crc_hi) | 0x7E
 *   escape: 0x7E and 0x7D are sent as 0x7D, byte ^ 0x20
 *   crc:    CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over type and data
 *
 * The radio chip runs the wM-Bus mode S PHY with frame format A: the hardware adds the block CRCs when
 * transmitting and checks and removes them when receiving. Telegrams therefore travel WITHOUT CRCs
 * (= knxrf::Frame::data, L field first).
 *
 * Bridge -> modem:
 *   HELLO      0x01  -                                 -> INFO
 *   TX         0x02  lbt_dbm i8, max_wait_ms u8, frame -> TX_DONE; lbt_dbm = MP_LBT_OFF: no listen-before-talk
 *   SET_POWER  0x03  deci_dbm i16                      -> ACK
 *   STATUS     0x04  -                                 -> STATUS_RESP
 * Modem -> bridge:
 *   INFO        0x81  proto u8, fw major u8, minor u8, patch u8
 *   TX_DONE     0x82  status u8 (MP_TX_*)
 *   ACK         0x83  command u8, status u8 (0 = ok), value i16 (e.g. power actually set, deci-dBm)
 *   STATUS_RESP 0x84  rx_ok u32, rx_error u32, tx u32, power deci_dbm i16
 *   RX          0x90  rssi_dbm i8, frame                (spontaneous)
 *   RX_ERROR    0x91  kind u8 (MP_RXERR_*), rssi_dbm i8 (spontaneous)
 *   RSSI        0x92  rssi_dbm i8 x n, one sample every MP_RSSI_PERIOD_MS while receiving (spontaneous)
 *   LOG         0x9F  text (spontaneous, e.g. at start)
 * Multi-byte values little endian. */
#ifndef MODEM_PROTO_H
#define MODEM_PROTO_H

#include <stddef.h>
#include <stdint.h>

#define MP_PROTO_VERSION 1

#define MP_FLAG 0x7E
#define MP_ESC 0x7D
#define MP_MAX_DATA 160 /* type + data, without CRC; telegrams are at most 64 bytes */

enum {
  MP_HELLO = 0x01,
  MP_TX = 0x02,
  MP_SET_POWER = 0x03,
  MP_STATUS = 0x04,
  MP_LED = 0x05, /* status LED (modem 0.2.0+): r g b, flash r g b, flash time in 10 ms; no reply */
  MP_INFO = 0x81,
  MP_TX_DONE = 0x82,
  MP_ACK = 0x83,
  MP_STATUS_RESP = 0x84,
  MP_RX = 0x90,
  MP_RX_ERROR = 0x91,
  MP_RSSI = 0x92,
  MP_LOG = 0x9F,
};

enum {
  MP_TX_OK = 0,
  MP_TX_OK_BUSY = 1, /* sent after max_wait_ms although the channel stayed busy */
  MP_TX_ERROR = 2,   /* radio refused or aborted the transmission */
  MP_TX_BAD_LEN = 3,
};

enum {
  MP_RXERR_FRAME = 1,    /* CRC or coding error */
  MP_RXERR_ABORTED = 2,
  MP_RXERR_OVERFLOW = 3,
};

#define MP_LBT_OFF 127
#define MP_RSSI_PERIOD_MS 5

static inline uint16_t mp_crc16(const uint8_t* d, size_t n) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < n; ++i) {
    crc ^= (uint16_t)(d[i] << 8);
    for (int b = 0; b < 8; ++b) crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
  }
  return crc;
}

static inline int mp_put_escaped(uint8_t b, uint8_t* out, size_t cap, size_t* o) {
  if (b == MP_FLAG || b == MP_ESC) {
    if (*o + 2 > cap) return 0;
    out[(*o)++] = MP_ESC;
    out[(*o)++] = (uint8_t)(b ^ 0x20);
  } else {
    if (*o + 1 > cap) return 0;
    out[(*o)++] = b;
  }
  return 1;
}

/* Encodes type + data into a frame. Returns the length, 0 if cap is too small.
 * Worst case: 2 + 2 * (1 + n + 2) bytes. */
static inline size_t mp_encode(uint8_t type, const uint8_t* data, size_t n, uint8_t* out, size_t cap) {
  size_t o = 0;
  uint16_t crc = mp_crc16(&type, 1);
  /* continue the CRC over the data */
  for (size_t i = 0; i < n; ++i) {
    crc ^= (uint16_t)(data[i] << 8);
    for (int k = 0; k < 8; ++k) crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
  }
  if (cap < 1) return 0;
  out[o++] = MP_FLAG;
  if (!mp_put_escaped(type, out, cap, &o)) return 0;
  for (size_t i = 0; i < n; ++i)
    if (!mp_put_escaped(data[i], out, cap, &o)) return 0;
  if (!mp_put_escaped((uint8_t)(crc & 0xFF), out, cap, &o) || !mp_put_escaped((uint8_t)(crc >> 8), out, cap, &o))
    return 0;
  if (o + 1 > cap) return 0;
  out[o++] = MP_FLAG;
  return o;
}

typedef struct {
  uint8_t buf[MP_MAX_DATA + 2]; /* type, data, CRC */
  size_t len;
  uint8_t esc;
  uint8_t overflow;
  uint32_t bad_crc; /* statistics */
} mp_decoder;

static inline void mp_decoder_init(mp_decoder* d) {
  d->len = 0;
  d->esc = 0;
  d->overflow = 0;
  d->bad_crc = 0;
}

/* Feeds one received byte. Returns the length of type + data (>= 1) when a complete, valid frame ended with
 * this byte; the frame is then in d->buf (buf[0] = type). Returns 0 otherwise. */
static inline size_t mp_decode(mp_decoder* d, uint8_t c) {
  if (c == MP_FLAG) {
    size_t n = d->len;
    const uint8_t ok = !d->overflow && !d->esc;
    d->len = 0;
    d->esc = 0;
    d->overflow = 0;
    if (!ok || n < 3) return 0; /* empty frame between two flags, or garbage */
    if (mp_crc16(d->buf, n - 2) != (uint16_t)(d->buf[n - 2] | d->buf[n - 1] << 8)) {
      ++d->bad_crc;
      return 0;
    }
    return n - 2;
  }
  if (d->overflow) return 0;
  if (c == MP_ESC) {
    d->esc = 1;
    return 0;
  }
  if (d->esc) {
    c ^= 0x20;
    d->esc = 0;
  }
  if (d->len >= sizeof(d->buf)) {
    d->overflow = 1;
    return 0;
  }
  d->buf[d->len++] = c;
  return 0;
}

static inline void mp_put16(uint8_t* p, uint16_t v) {
  p[0] = (uint8_t)v;
  p[1] = (uint8_t)(v >> 8);
}
static inline void mp_put32(uint8_t* p, uint32_t v) {
  mp_put16(p, (uint16_t)v);
  mp_put16(p + 2, (uint16_t)(v >> 16));
}
static inline uint16_t mp_get16(const uint8_t* p) { return (uint16_t)(p[0] | p[1] << 8); }
static inline uint32_t mp_get32(const uint8_t* p) { return mp_get16(p) | (uint32_t)mp_get16(p + 2) << 16; }

#endif /* MODEM_PROTO_H */
