// Host tests of the ZWA-2 command mode: pio test -e native
#include <unity.h>

#include "../../src/cmd_mode.h"

using cmdmode::Action;
using cmdmode::CommandMode;

void setUp() {}
void tearDown() {}

static void trigger(CommandMode& m, uint32_t t = 1000) {
  TEST_ASSERT_EQUAL(Action::None, m.onLineCoding(150, t));
  TEST_ASSERT_EQUAL(Action::None, m.onLineCoding(300, t + 100));
  TEST_ASSERT_EQUAL(Action::Prompt, m.onLineCoding(600, t + 200));
  TEST_ASSERT_TRUE(m.active());
}

static void test_trigger_sequence() {
  CommandMode m;
  TEST_ASSERT_FALSE(m.active());
  trigger(m);
}

static void test_other_bauds_in_between_are_ignored() {
  CommandMode m;
  m.onLineCoding(150, 0);
  m.onLineCoding(9600, 10);  // e.g. an OS resetting the port to a default
  m.onLineCoding(300, 20);
  m.onLineCoding(115200, 30);
  TEST_ASSERT_EQUAL(Action::Prompt, m.onLineCoding(600, 40));
}

static void test_wrong_order_does_not_trigger() {
  CommandMode m;
  m.onLineCoding(300, 0);
  m.onLineCoding(600, 10);
  m.onLineCoding(150, 20);
  TEST_ASSERT_EQUAL(Action::None, m.onLineCoding(600, 30));
  TEST_ASSERT_FALSE(m.active());
}

static void test_timeout_resets_the_sequence() {
  CommandMode m;
  m.onLineCoding(150, 0);
  m.onLineCoding(300, 100);
  TEST_ASSERT_EQUAL(Action::None, m.onLineCoding(600, 5200));
  TEST_ASSERT_FALSE(m.active());
  trigger(m, 6000);  // a fresh sequence works again
}

static void test_zbt2_sequence_ending_with_1200_does_not_trigger() {
  CommandMode m;  // the ZBT-2 uses 150/300/1200; the ZWA-2 bridge (and we) 150/300/600
  m.onLineCoding(150, 0);
  m.onLineCoding(300, 100);
  TEST_ASSERT_EQUAL(Action::None, m.onLineCoding(1200, 200));
  TEST_ASSERT_FALSE(m.active());
}

static void test_two_letter_commands() {
  struct {
    const char* cmd;
    Action action;
  } cases[] = {
      {"BZ", Action::RadioBootloader}, {"bz", Action::RadioBootloader}, {"BE", Action::EspBootloader},
      {"RZ", Action::RadioReset},      {"re", Action::EspRestart},      {"BQ", Action::Unknown},
  };
  for (auto& c : cases) {
    CommandMode m;
    trigger(m);
    TEST_ASSERT_EQUAL(Action::None, m.onByte(c.cmd[0]));
    TEST_ASSERT_TRUE(m.active());
    TEST_ASSERT_EQUAL_MESSAGE(c.action, m.onByte(c.cmd[1]), c.cmd);
    TEST_ASSERT_FALSE(m.active());
  }
}

static void test_info_stays_and_x_exits() {
  CommandMode m;
  trigger(m);
  TEST_ASSERT_EQUAL(Action::Info, m.onByte('I'));
  TEST_ASSERT_TRUE(m.active());
  TEST_ASSERT_EQUAL(Action::Info, m.onByte('i'));
  TEST_ASSERT_EQUAL(Action::Exit, m.onByte('x'));
  TEST_ASSERT_FALSE(m.active());
  TEST_ASSERT_EQUAL(Action::None, m.onByte('B'));  // inactive: bytes are not commands
}

static void test_unknown_command_exits() {
  CommandMode m;
  trigger(m);
  TEST_ASSERT_EQUAL(Action::Unknown, m.onByte('{'));
  TEST_ASSERT_FALSE(m.active());
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_trigger_sequence);
  RUN_TEST(test_other_bauds_in_between_are_ignored);
  RUN_TEST(test_wrong_order_does_not_trigger);
  RUN_TEST(test_timeout_resets_the_sequence);
  RUN_TEST(test_zbt2_sequence_ending_with_1200_does_not_trigger);
  RUN_TEST(test_two_letter_commands);
  RUN_TEST(test_info_stays_and_x_exits);
  RUN_TEST(test_unknown_command_exits);
  return UNITY_END();
}
