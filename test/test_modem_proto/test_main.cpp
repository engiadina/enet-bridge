// Host tests of the radio modem protocol (ZWA-2): pio test -e native
#include <string.h>
#include <unity.h>

#include "../../src/modem_proto.h"

void setUp() {}
void tearDown() {}

// Feeds a byte stream into the decoder, returns the length of the last complete frame (0 if none).
static size_t feed(mp_decoder& d, const uint8_t* s, size_t n, int* frames = nullptr) {
  size_t last = 0;
  for (size_t i = 0; i < n; ++i) {
    size_t r = mp_decode(&d, s[i]);
    if (r) {
      last = r;
      if (frames) ++*frames;
    }
  }
  return last;
}

static void test_crc_reference() {
  const uint8_t s[] = {'1', '2', '3', '4', '5', '6', '7', '8', '9'};
  TEST_ASSERT_EQUAL_HEX16(0x29B1, mp_crc16(s, sizeof(s)));  // CRC-16/CCITT-FALSE check value
}

static void test_roundtrip_with_escapes() {
  const uint8_t data[] = {0x7E, 0x7D, 0x00, 0xFF, 0x5E, 0x5D, 0x44};
  uint8_t out[64];
  size_t n = mp_encode(MP_RX, data, sizeof(data), out, sizeof(out));
  TEST_ASSERT_GREATER_THAN(0, n);
  TEST_ASSERT_EQUAL_HEX8(MP_FLAG, out[0]);
  TEST_ASSERT_EQUAL_HEX8(MP_FLAG, out[n - 1]);
  for (size_t i = 1; i < n - 1; ++i) TEST_ASSERT_NOT_EQUAL(MP_FLAG, out[i]);  // no flag inside the frame
  mp_decoder d;
  mp_decoder_init(&d);
  size_t len = feed(d, out, n);
  TEST_ASSERT_EQUAL(1 + sizeof(data), len);
  TEST_ASSERT_EQUAL_HEX8(MP_RX, d.buf[0]);
  TEST_ASSERT_EQUAL_MEMORY(data, d.buf + 1, sizeof(data));
}

static void test_empty_payload() {
  uint8_t out[16];
  size_t n = mp_encode(MP_HELLO, nullptr, 0, out, sizeof(out));
  mp_decoder d;
  mp_decoder_init(&d);
  TEST_ASSERT_EQUAL(1, feed(d, out, n));
  TEST_ASSERT_EQUAL_HEX8(MP_HELLO, d.buf[0]);
}

static void test_corrupted_byte_is_dropped_and_next_frame_decodes() {
  const uint8_t data[] = {1, 2, 3};
  uint8_t a[32], b[32];
  size_t na = mp_encode(MP_TX_DONE, data, sizeof(data), a, sizeof(a));
  size_t nb = mp_encode(MP_INFO, data, sizeof(data), b, sizeof(b));
  a[2] ^= 0x01;
  mp_decoder d;
  mp_decoder_init(&d);
  int frames = 0;
  feed(d, a, na, &frames);
  TEST_ASSERT_EQUAL(0, frames);
  TEST_ASSERT_EQUAL(1, d.bad_crc);
  TEST_ASSERT_EQUAL(4, feed(d, b, nb, &frames));
  TEST_ASSERT_EQUAL(1, frames);
  TEST_ASSERT_EQUAL_HEX8(MP_INFO, d.buf[0]);
}

static void test_garbage_before_frame_and_back_to_back_frames() {
  uint8_t s[128];
  size_t n = 0;
  const uint8_t junk[] = {0x55, 0x12, 0x7D, 0x99};  // e.g. bootloader text or a cut-off frame
  memcpy(s, junk, sizeof(junk));
  n += sizeof(junk);
  const uint8_t v = 0x42;
  n += mp_encode(MP_RSSI, &v, 1, s + n, sizeof(s) - n);
  n += mp_encode(MP_RSSI, &v, 1, s + n, sizeof(s) - n);  // shares no flag, both decode
  mp_decoder d;
  mp_decoder_init(&d);
  int frames = 0;
  feed(d, s, n, &frames);
  TEST_ASSERT_EQUAL(2, frames);
}

static void test_overflow_resyncs_at_next_flag() {
  mp_decoder d;
  mp_decoder_init(&d);
  for (int i = 0; i < 400; ++i) mp_decode(&d, 0x11);  // far longer than MP_MAX_DATA
  uint8_t out[16];
  size_t n = mp_encode(MP_HELLO, nullptr, 0, out, sizeof(out));
  int frames = 0;
  feed(d, out, n, &frames);
  TEST_ASSERT_EQUAL(1, frames);
}

static void test_encode_respects_capacity() {
  uint8_t data[10];
  memset(data, MP_FLAG, sizeof(data));  // every byte doubles
  uint8_t out[64];
  TEST_ASSERT_EQUAL(0, mp_encode(MP_TX, data, sizeof(data), out, 20));
  TEST_ASSERT_GREATER_THAN(20, mp_encode(MP_TX, data, sizeof(data), out, sizeof(out)));
}

static void test_little_endian_helpers() {
  uint8_t p[4];
  mp_put32(p, 0x12345678);
  TEST_ASSERT_EQUAL_HEX8(0x78, p[0]);
  TEST_ASSERT_EQUAL_HEX32(0x12345678, mp_get32(p));
  mp_put16(p, (uint16_t)-35);
  TEST_ASSERT_EQUAL(-35, (int16_t)mp_get16(p));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_crc_reference);
  RUN_TEST(test_roundtrip_with_escapes);
  RUN_TEST(test_empty_payload);
  RUN_TEST(test_corrupted_byte_is_dropped_and_next_frame_decodes);
  RUN_TEST(test_garbage_before_frame_and_back_to_back_frames);
  RUN_TEST(test_overflow_resyncs_at_next_flag);
  RUN_TEST(test_encode_respects_capacity);
  RUN_TEST(test_little_endian_helpers);
  return UNITY_END();
}
