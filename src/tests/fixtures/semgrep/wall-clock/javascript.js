const started = Date.now();
const elapsed = Date.now() - started; // ruleid: wall-clock-for-duration-or-naive-time
const monotonicElapsed = performance.now() - started;
