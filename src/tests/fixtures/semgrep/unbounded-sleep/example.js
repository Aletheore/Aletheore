async function poll() {
  while (true) { // ruleid: blocking-sleep-in-unbounded-loop-javascript
    await sleep(1000);
  }
  for (let i = 0; i < 10; i++) await sleep(1000);
}
