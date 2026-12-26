class ClockUse {
  long elapsed(long started) { return System.currentTimeMillis() - started; } // ruleid: wall-clock-for-duration-or-naive-time
}
