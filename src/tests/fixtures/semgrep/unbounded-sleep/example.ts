async function poll() {
  while (true) { // ruleid: blocking-sleep-in-unbounded-loop-javascript
    await sleep(1000);
  }
}
