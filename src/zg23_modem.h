// Driver for the radio modem firmware on the EFR32ZG23 of the Home Assistant Connect ZWA-2 (protocol:
// modem_proto.h). Takes the place of the CC1101 in main.cpp on the ZWA-2 (ENET_BOARD_ZWA2).
//
// The modem delivers telegrams already checked and without block CRCs; it transmits telegrams without CRCs.
// Listen-before-talk: the modem streams RSSI samples, the noise floor (noise_floor.h) is estimated here as with
// the CC1101, and every transmission carries the resulting busy threshold.
#pragma once

#if defined(ENET_BOARD_ZWA2)

#include <Arduino.h>

#include "modem_proto.h"
#include "noise_floor.h"

class Zg23Modem {
 public:
  enum TxResult : uint8_t { TX_OK, TX_BUSY, TX_ERROR, TX_TIMEOUT, TX_TOO_LONG };

  struct RxFrame {
    uint8_t data[64];  // telegram without CRCs, L field first
    uint8_t len;
    int8_t rssi;       // dBm
  };

  // port must already be running at 115200 baud (zwa2::begin). Sends HELLO and waits for INFO.
  bool begin(HardwareSerial& port);
  // Call in every loop(): reads the UART and handles the messages of the modem.
  void poll();
  // Next received telegram (small queue).
  bool receive(RxFrame& f);
  // Next receive error reported by the modem (CRC/coding, aborted, overflow).
  bool receiveError(uint8_t& kind, int8_t& rssi);
  // Transmits a telegram (without CRCs); waits for the result of the modem. maxWaitMs: listen-before-talk.
  TxResult transmit(const uint8_t* frame, size_t len, uint16_t maxWaitMs = 30);
  bool lbtOverrun() const { return lbtOverrun_; }  // last transmit: sent despite busy channel
  bool setPower(int16_t deciDbm);
  // Status LED (modem 0.2.0+): base colour, flash colour for every telegram, flash time in 10 ms; no reply.
  void setLed(const uint8_t rgb[3], const uint8_t flash[3], uint8_t flash10ms);
  // Keeps the link alive: asks for the status every second. false = no answer for 3 s.
  bool alive(uint32_t now);
  // The link was interrupted (e.g. pass-through to the bootloader): drop partial data.
  void reset();

  NoiseFloor& noise() { return noise_; }
  // RSSI statistics of the sample stream since resetRssiStats() (diagnostics)
  void resetRssiStats() {
    rssiMin_ = 127;
    rssiMax_ = -128;
    samples_ = busySamples_ = 0;
  }
  int8_t rssiMin() const { return rssiMin_; }
  int8_t rssiMax() const { return rssiMax_; }
  uint32_t samples() const { return samples_; }
  uint32_t busySamples() const { return busySamples_; }
  uint8_t protoVersion() const { return proto_; }
  const char* fwVersion() const { return fw_; }
  int16_t powerDeciDbm() const { return power_; }
  uint32_t modemRxOk() const { return rxOk_; }
  uint32_t modemRxError() const { return rxErr_; }
  uint32_t badCrc() const { return dec_.bad_crc; }

 private:
  void send(uint8_t type, const uint8_t* data, size_t n);
  // Reads and handles messages until type arrives or timeoutMs passes; returns its data length or -1.
  int waitFor(uint8_t type, uint32_t timeoutMs);
  void handle(const uint8_t* m, size_t n);

  HardwareSerial* port_ = nullptr;
  mp_decoder dec_{};
  NoiseFloor noise_;
  static constexpr int kRxQueue = 4;
  RxFrame rxq_[kRxQueue];
  uint8_t rxHead_ = 0, rxCount_ = 0;
  uint8_t errKind_ = 0;
  int8_t errRssi_ = 0;
  bool errPending_ = false;
  uint8_t lastType_ = 0;
  uint8_t last_[MP_MAX_DATA];
  size_t lastLen_ = 0;
  bool lbtOverrun_ = false;
  uint8_t proto_ = 0;
  char fw_[12] = "";
  int16_t power_ = 0;
  uint32_t rxOk_ = 0, rxErr_ = 0;
  uint32_t lastHeard_ = 0, lastAsk_ = 0;
  int8_t rssiMin_ = 127, rssiMax_ = -128;
  uint32_t samples_ = 0, busySamples_ = 0;
};

#endif
