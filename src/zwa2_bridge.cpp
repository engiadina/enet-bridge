// Command mode and pass-through of the Home Assistant Connect ZWA-2, see zwa2_bridge.h and cmd_mode.h.
// Behaviour and timing follow the bridge firmware of Nabu Casa (NabuCasa/zwave-esp-bridge, Apache-2.0).
#if defined(ENET_BOARD_ZWA2)

#include "zwa2_bridge.h"

#include <Arduino.h>
#include <USB.h>

#include "cmd_mode.h"
#include "driver/gpio.h"
#include "esp32-hal-tinyusb.h"

#if ARDUINO_USB_MODE || !ARDUINO_USB_CDC_ON_BOOT
#error "ZWA-2: needs TinyUSB CDC as Serial (ARDUINO_USB_MODE=0, ARDUINO_USB_CDC_ON_BOOT=1) for the baud rate trigger"
#endif

namespace zwa2 {

namespace {

cmdmode::CommandMode cmd;
portMUX_TYPE cmdLock = portMUX_INITIALIZER_UNLOCKED;  // line coding events come from the USB event task
volatile bool promptPending = false;
volatile uint32_t hostBaud = kRadioBaud;
uint32_t radioBaud = kRadioBaud;
bool passThroughOn = false;
bool passThroughAlwaysOn = false;
const char* fwVersion = "";

void radioPinsInit() {
  // Inactive levels first, otherwise configuring the pins resets the ZG23
  gpio_set_level((gpio_num_t)kPinRadioReset, 1);
  gpio_set_level((gpio_num_t)kPinRadioBoot, 1);

  gpio_config_t io = {};
  io.intr_type = GPIO_INTR_DISABLE;
  io.mode = GPIO_MODE_OUTPUT;
  io.pin_bit_mask = 1ULL << kPinRadioBoot;
  io.pull_up_en = GPIO_PULLUP_ENABLE;
  io.pull_down_en = GPIO_PULLDOWN_DISABLE;
  gpio_config(&io);

  // RESET only driven while resetting; open drain so a debugger can still drive it
  io = {};
  io.intr_type = GPIO_INTR_DISABLE;
  io.mode = GPIO_MODE_OUTPUT_OD;
  io.pin_bit_mask = 1ULL << kPinRadioReset;
  io.pull_up_en = GPIO_PULLUP_DISABLE;
  io.pull_down_en = GPIO_PULLDOWN_DISABLE;
  gpio_config(&io);
}

void radioBootloader() {
  gpio_set_level((gpio_num_t)kPinRadioBoot, 1);
  gpio_set_level((gpio_num_t)kPinRadioReset, 0);
  delay(100);
  gpio_set_level((gpio_num_t)kPinRadioBoot, 0);  // held low while the ZG23 starts: bootloader stays active
  gpio_set_level((gpio_num_t)kPinRadioReset, 1);
  delay(500);
  gpio_set_level((gpio_num_t)kPinRadioBoot, 1);
}

void radioReset() {
  gpio_set_level((gpio_num_t)kPinRadioReset, 0);
  delay(50);
  gpio_set_level((gpio_num_t)kPinRadioReset, 1);
}

// Radio UART at another baud rate. A full restart of the UART: Serial1.updateBaudRate() left the link to the ZG23
// garbled until the next ESP restart (seen on the device).
void setRadioBaud(uint32_t baud) {
  radioBaud = baud;
  Serial1.end();
  Serial1.setRxBufferSize(2048);
  Serial1.begin(baud, SERIAL_8N1, kPinRadioRx, kPinRadioTx);
}

void onUsbEvent(void*, esp_event_base_t base, int32_t id, void* data) {
  if (base != ARDUINO_USB_CDC_EVENTS || id != ARDUINO_USB_CDC_LINE_CODING_EVENT) return;
  const uint32_t baud = ((arduino_usb_cdc_event_data_t*)data)->line_coding.bit_rate;
  portENTER_CRITICAL(&cmdLock);
  const cmdmode::Action a = cmd.onLineCoding(baud, millis());
  portEXIT_CRITICAL(&cmdLock);
  if (a == cmdmode::Action::Prompt) {
    promptPending = true;
  } else {
    hostBaud = baud;  // like the original, the radio chip UART follows every baud rate except the final trigger
  }
}

void execute(cmdmode::Action a) {
  switch (a) {
    case cmdmode::Action::Info:
      Serial.printf("eNet bridge\r\nversion %s\r\n", fwVersion);
      break;
    case cmdmode::Action::RadioBootloader:
      radioBootloader();
      passThroughOn = true;  // the host now talks XMODEM to the Gecko bootloader
      break;
    case cmdmode::Action::RadioReset:
      radioReset();
      passThroughOn = passThroughAlwaysOn;
      if (!passThroughOn && radioBaud != kRadioBaud) setRadioBaud(kRadioBaud);  // the modem driver's fixed rate
      break;
    case cmdmode::Action::EspBootloader:
      Serial.flush();
      delay(500);
      usb_persist_restart(RESTART_BOOTLOADER);  // uninstalls USB, sets forced download boot, restarts
      break;
    case cmdmode::Action::EspRestart:
      Serial.flush();
      delay(100);
      ESP.restart();
      break;
    default:
      break;
  }
}

void pumpPassThrough() {
  if (hostBaud != radioBaud) setRadioBaud(hostBaud);
  uint8_t buf[256];
  size_t n = Serial1.available();
  if (n) {
    n = Serial1.readBytes(buf, n < sizeof(buf) ? n : sizeof(buf));
    Serial.write(buf, n);
  }
  n = Serial.available();
  if (n) {
    n = Serial.readBytes(buf, n < sizeof(buf) ? n : sizeof(buf));
    Serial1.write(buf, n);
  }
}

}  // namespace

void begin(const char* version, bool passThroughAlways) {
  fwVersion = version;
  passThroughAlwaysOn = passThroughAlways;
  passThroughOn = passThroughAlways;
  radioPinsInit();
  Serial1.setRxBufferSize(2048);
  Serial1.begin(kRadioBaud, SERIAL_8N1, kPinRadioRx, kPinRadioTx);
  Serial.onEvent(ARDUINO_USB_CDC_LINE_CODING_EVENT, onUsbEvent);
}

bool poll() {
  if (promptPending) {
    promptPending = false;
    Serial.print("cmd> ");
  }
  bool active;
  portENTER_CRITICAL(&cmdLock);
  active = cmd.active();
  portEXIT_CRITICAL(&cmdLock);
  if (active) {
    while (Serial.available()) {
      const uint8_t c = (uint8_t)Serial.read();
      portENTER_CRITICAL(&cmdLock);
      const cmdmode::Action a = cmd.onByte(c);
      active = cmd.active();
      portEXIT_CRITICAL(&cmdLock);
      execute(a);
      if (!active) break;  // the rest belongs to the normal data stream
    }
    return true;
  }
  if (passThroughOn) {
    pumpPassThrough();
    return true;
  }
  return false;
}

bool passThrough() { return passThroughOn; }

}  // namespace zwa2

#endif
