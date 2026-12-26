from datetime import datetime, timezone
started = time.time()
elapsed = time.time() - started  # ruleid: wall-clock-for-duration-or-naive-time
created = datetime.now()  # ruleid: wall-clock-for-duration-or-naive-time
aware = datetime.now(timezone.utc)
elapsed_monotonic = time.monotonic() - started
