// The Stick's battery percentage (battery_gauge.h): the voltage curve, the sample period, the smoothing, the
// hysteresis and a failed PMIC read.
// Build + run: g++ -std=c++17 -I.. test_battery.cpp -o /tmp/tbat && /tmp/tbat
#include "battery_gauge.h"
#include "check.h"

#include <initializer_list>

using namespace brx;

static void test_curve() {
  CHECK_EQ(battery_pct_from_mv(4200), 100);
  CHECK_EQ(battery_pct_from_mv(4180), 100);
  CHECK_EQ(battery_pct_from_mv(3800), 48);
  CHECK_EQ(battery_pct_from_mv(3850), 56);  // between two points
  CHECK_EQ(battery_pct_from_mv(3600), 10);
  CHECK_EQ(battery_pct_from_mv(3300), 0);
  CHECK_EQ(battery_pct_from_mv(3000), 0);
  // It never goes down as the voltage goes up.
  for (int mv = 3000; mv < 4300; ++mv) CHECK(battery_pct_from_mv(mv + 1) >= battery_pct_from_mv(mv));
}

static void test_gauge() {
  BatteryGauge g;
  CHECK_EQ(g.pct(), -1);  // nothing read yet: the screen shows no glyph and the status sends no battery
  uint32_t t = 0;
  // The first reads show nothing; then their highest shows: a sag at boot (the Wi-Fi join, 3300 mV, 0 %)
  // cannot show the low-battery screen on a healthy cell.
  static_assert(BATTERY_FIRST_SAMPLES == 4, "the reads below are four");
  for (int mv : {3800, 3300, 3700}) {
    g.sample(mv, t += BATTERY_SAMPLE_MS);
    CHECK_EQ(g.pct(), -1);
  }
  g.sample(3700, t += BATTERY_SAMPLE_MS);
  CHECK_EQ(g.pct(), 48);  // the highest read, 3800 mV (not the last, not the average)
  // A read before the period is over is ignored.
  g.sample(3300, t + BATTERY_SAMPLE_MS - 1);
  CHECK_EQ(g.pct(), 48);
  // A radio burst sags one sample: the mean moves 1/16 of the way, and the shown value does not flicker.
  t += BATTERY_SAMPLE_MS;
  g.sample(3700, t);
  CHECK_EQ(g.pct(), 48);
  t += BATTERY_SAMPLE_MS;
  g.sample(3800, t);
  CHECK_EQ(g.pct(), 48);
  // A real drop shows once the mean has moved BATTERY_STEP_PCT points.
  for (int i = 0; i < 80; ++i) g.sample(3700, t += BATTERY_SAMPLE_MS);
  const int low = g.pct();
  CHECK(low >= 28 && low < 28 + BATTERY_STEP_PCT);  // 3700 mV is 28 %; the shown value lags by less than a step
  // Failed reads: two keep the last value, the third makes it unknown; good reads then start again.
  g.sample(0, t += BATTERY_SAMPLE_MS);
  g.sample(-1, t += BATTERY_SAMPLE_MS);
  CHECK_EQ(g.pct(), low);
  g.sample(9999, t += BATTERY_SAMPLE_MS);
  CHECK_EQ(g.pct(), -1);
  for (int i = 0; i < BATTERY_FIRST_SAMPLES; ++i) g.sample(3600, t += BATTERY_SAMPLE_MS);
  CHECK_EQ(g.pct(), 10);  // the new reads only: the old mean (3700 mV) is not kept as a higher read
  // A slow charge reaches 100.
  for (int i = 0; i < 200; ++i) g.sample(4200, t += BATTERY_SAMPLE_MS);
  CHECK_EQ(g.pct(), 100);
}

int main() {
  test_curve();
  test_gauge();
  return report("battery gauge: all checks passed");
}
