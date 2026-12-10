// Driver for the ZG23 radio modem of the Home Assistant Connect ZWA-2, see zg23_modem.h.
#if defined(ENET_BOARD_ZWA2)

#include "zg23_modem.h"

#include <string.h>

void Zg23Modem::send(uint8_t type, const uint8_t* data, size_t n) {
  uint8_t out[2 + 2 * (1 + MP_MAX_DATA + 2)];
  size_t len = mp_encode(type, data, n, out, sizeof(out));
  if (len) port_->write(out, len);
}

void Zg23Modem::handle(const uint8_t* m, size_t n) {
  lastHeard_ = millis();
  const uint8_t type = m[0];
  const uint8_t* d = m + 1;
  const size_t dl = n - 1;
  switch (type) {
    case MP_INFO:
      if (dl >= 4) {
        proto_ = d[0];
        snprintf(fw_, sizeof(fw_), "%u.%u.%u", d[1], d[2], d[3]);
      }
      break;
    case MP_STATUS_RESP:
      if (dl >= 14) {
        rxOk_ = mp_get32(d);
        rxErr_ = mp_get32(d + 4);
        power_ = (int16_t)mp_get16(d + 12);
      }
      break;
    case MP_ACK:
      if (dl >= 4 && d[0] == MP_SET_POWER && d[1] == 0) power_ = (int16_t)mp_get16(d + 2);
      break;
    case MP_RX:
      if (dl >= 2 && dl - 1 <= sizeof(rxq_[0].data)) {
        if (rxCount_ == kRxQueue) {  // full: drop the oldest
          rxHead_ = (rxHead_ + 1) % kRxQueue;
          --rxCount_;
        }
        RxFrame& f = rxq_[(rxHead_ + rxCount_) % kRxQueue];
        f.rssi = (int8_t)d[0];
        f.len = (uint8_t)(dl - 1);
        memcpy(f.data, d + 1, f.len);
        ++rxCount_;
      }
      break;
    case MP_RX_ERROR:
      if (dl >= 2) {
        errKind_ = d[0];
        errRssi_ = (int8_t)d[1];
        errPending_ = true;
      }
      break;
    case MP_RSSI:
      for (size_t i = 0; i < dl; ++i) {
        const int8_t r = (int8_t)d[i];
        if (noise_.sample(r)) ++busySamples_;
        if (r < rssiMin_) rssiMin_ = r;
        if (r > rssiMax_) rssiMax_ = r;
        ++samples_;
      }
      break;
    default:  // TX_DONE, LOG and replies are picked up by waitFor
      break;
  }
  lastType_ = type;
  lastLen_ = dl < sizeof(last_) ? dl : sizeof(last_);
  memcpy(last_, d, lastLen_);
}

void Zg23Modem::poll() {
  if (!port_) return;
  while (port_->available()) {
    size_t n = mp_decode(&dec_, (uint8_t)port_->read());
    if (n) handle(dec_.buf, n);
  }
}

int Zg23Modem::waitFor(uint8_t type, uint32_t timeoutMs) {
  const uint32_t t0 = millis();
  lastType_ = 0;
  while (millis() - t0 < timeoutMs) {
    while (port_->available()) {
      size_t n = mp_decode(&dec_, (uint8_t)port_->read());
      if (!n) continue;
      handle(dec_.buf, n);
      if (lastType_ == type) return (int)lastLen_;
    }
    delayMicroseconds(200);
  }
  return -1;
}

bool Zg23Modem::begin(HardwareSerial& port) {
  port_ = &port;
  reset();
  for (int i = 0; i < 3; ++i) {
    send(MP_HELLO, nullptr, 0);
    if (waitFor(MP_INFO, 300) >= 4) return proto_ == MP_PROTO_VERSION;
  }
  return false;
}

void Zg23Modem::reset() {
  mp_decoder_init(&dec_);
  rxCount_ = 0;
  errPending_ = false;
}

bool Zg23Modem::receive(RxFrame& f) {
  if (!rxCount_) return false;
  f = rxq_[rxHead_];
  rxHead_ = (rxHead_ + 1) % kRxQueue;
  --rxCount_;
  return true;
}

bool Zg23Modem::receiveError(uint8_t& kind, int8_t& rssi) {
  if (!errPending_) return false;
  errPending_ = false;
  kind = errKind_;
  rssi = errRssi_;
  return true;
}

Zg23Modem::TxResult Zg23Modem::transmit(const uint8_t* frame, size_t len, uint16_t maxWaitMs) {
  lbtOverrun_ = false;
  if (!port_) return TX_ERROR;
  if (len < 2 || len > 64) return TX_TOO_LONG;
  uint8_t p[2 + 64];
  int8_t lbt = MP_LBT_OFF;
  if (noise_.ready()) {
    float th = noise_.threshold();
    lbt = (int8_t)(th < -127 ? -127 : th > 0 ? 0 : lroundf(th));
  }
  p[0] = (uint8_t)lbt;
  p[1] = (uint8_t)(maxWaitMs > 255 ? 255 : maxWaitMs);
  memcpy(p + 2, frame, len);
  send(MP_TX, p, len + 2);
  // UART ~13 ms for a long telegram, waiting for a free channel, air time ~40 ms
  if (waitFor(MP_TX_DONE, maxWaitMs + 150) < 1) return TX_TIMEOUT;
  switch (last_[0]) {
    case MP_TX_OK:
      return TX_OK;
    case MP_TX_OK_BUSY:
      lbtOverrun_ = true;
      return TX_OK;
    case MP_TX_BAD_LEN:
      return TX_TOO_LONG;
    default:
      return TX_ERROR;
  }
}

void Zg23Modem::setLed(const uint8_t rgb[3], const uint8_t flash[3], uint8_t flash10ms) {
  const uint8_t d[7] = {rgb[0], rgb[1], rgb[2], flash[0], flash[1], flash[2], flash10ms};
  send(MP_LED, d, sizeof(d));
}

bool Zg23Modem::setPower(int16_t deciDbm) {
  uint8_t p[2];
  mp_put16(p, (uint16_t)deciDbm);
  send(MP_SET_POWER, p, 2);
  return waitFor(MP_ACK, 200) >= 4 && last_[0] == MP_SET_POWER && last_[1] == 0;
}

bool Zg23Modem::alive(uint32_t now) {
  if (!port_) return false;
  if (now - lastAsk_ >= 1000) {
    lastAsk_ = now;
    send(MP_STATUS, nullptr, 0);
  }
  return now - lastHeard_ < 3000;
}

#endif
