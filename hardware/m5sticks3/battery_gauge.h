// battery_gauge.h - the Stick's battery percentage from the PMIC's battery voltage (Tony 2026-11-29, at the
// bench: show the Stick's battery). Pure: no Arduino. The .ino reads M5.Power.getBatteryVoltage() (the StickS3's
// M5PM1 PMIC, in mV; 0 or less when the read failed) and feeds it to sample() on every loop; the gauge itself
// keeps the sample period.
//
// Why not M5.Power.getBatteryLevel(): on the StickS3 it maps the voltage linearly from 3.3 V to 4.1 V, which
// reads a half-used cell as about 60 % and an almost flat one (3.6 V) as about 37 %. The table below follows the
// usual single-cell LiPo curve at a light load. UNPROVEN on this cell: bench step P24 checks it.
//
// The reading moves slowly and does not flicker: each sample (every 2 s) moves a running mean 1/16 of the way (the voltage
// sags and recovers with the radio's bursts), and the shown percentage changes only when the mean's percentage
// is BATTERY_STEP_PCT or more points away from it. A charging cell reads high: the percentage then follows the charger's
// voltage, not the charge held.
#pragma once
#include <cstdint>
#include <cstdlib>

namespace brx {

constexpr uint32_t BATTERY_SAMPLE_MS = 2000;
constexpr int BATTERY_INVALID_LIMIT = 3;  // this many failed reads in a row: the percentage is unknown (-1)
constexpr int BATTERY_MIN_MV = 2500;      // below this (or above the max) a read is a fault, not a cell
constexpr int BATTERY_MAX_MV = 4500;
constexpr int BATTERY_FIRST_SAMPLES = 4;  // the highest of these is the first value shown
constexpr int BATTERY_STEP_PCT = 3;      // the shown value moves only this far at a time (no flicker)

// The percentage for a cell voltage, by linear steps between the points of the curve.
inline int battery_pct_from_mv(int mv) {
  static const int curve[][2] = {{3300, 0},  {3500, 5},  {3600, 10}, {3650, 18}, {3700, 28}, {3750, 38},
                                 {3800, 48}, {3900, 65}, {4000, 78}, {4100, 90}, {4180, 100}};
  const int n = sizeof curve / sizeof curve[0];
  if (mv <= curve[0][0]) return 0;
  if (mv >= curve[n - 1][0]) return 100;
  int i = 1;
  while (mv > curve[i][0]) ++i;  // stops: mv is below the last point
  const int v0 = curve[i - 1][0], p0 = curve[i - 1][1], v1 = curve[i][0], p1 = curve[i][1];
  return p0 + (mv - v0) * (p1 - p0) / (v1 - v0);
}

class BatteryGauge {
 public:
  // -1 until BATTERY_FIRST_SAMPLES good reads, and after BATTERY_INVALID_LIMIT failed reads in a row.
  int pct() const { return shown_; }

  // Call on every loop with the PMIC read, or skip the read and call due() first: sample() ignores a call that
  // comes before the period is over.
  bool due(uint32_t now_ms) const { return !started_ || (uint32_t)(now_ms - last_ms_) >= BATTERY_SAMPLE_MS; }

  void sample(int mv, uint32_t now_ms) {
    if (!due(now_ms)) return;
    started_ = true;
    last_ms_ = now_ms;
    if (mv < BATTERY_MIN_MV || mv > BATTERY_MAX_MV) {
      if (++invalid_ >= BATTERY_INVALID_LIMIT) {
        mean_mv16_ = 0;  // start again from the next good reads
        count_ = 0;
        shown_ = -1;
      }
      return;
    }
    invalid_ = 0;
    // The mean is kept in 1/16 mV, so the 1/16 step does not round away. The first BATTERY_FIRST_SAMPLES reads are
    // their highest and show nothing yet: a radio burst only lowers a read, so the Wi-Fi join at boot cannot
    // show 0 % (and the low-battery screen) on a healthy cell.
    if (count_ < BATTERY_FIRST_SAMPLES) {
      if (mv * 16 > mean_mv16_) mean_mv16_ = mv * 16;
      if (++count_ < BATTERY_FIRST_SAMPLES) return;
    } else {
      mean_mv16_ += (mv * 16 - mean_mv16_) / 16;
    }
    const int now_pct = battery_pct_from_mv((mean_mv16_ + 8) / 16);
    const bool end = now_pct == 0 || now_pct == 100;  // the ends are always reachable
    if (shown_ < 0 || end || std::abs(now_pct - shown_) >= BATTERY_STEP_PCT) shown_ = now_pct;
  }

 private:
  bool started_ = false;
  uint32_t last_ms_ = 0;
  int invalid_ = 0;
  int32_t mean_mv16_ = 0;
  int count_ = 0;  // good reads since the start (or since the value became unknown), up to BATTERY_FIRST_SAMPLES
  int shown_ = -1;
};

}  // namespace brx
