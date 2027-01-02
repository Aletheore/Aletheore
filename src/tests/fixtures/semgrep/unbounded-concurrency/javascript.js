await Promise.all(items.map(processItem)); // ruleid: javascript-unbounded-concurrent-fanout
await Promise.allSettled(items.map(processItem)); // ruleid: javascript-unbounded-concurrent-fanout
await Promise.any(items.map(processItem)); // ruleid: javascript-unbounded-concurrent-fanout
await Promise.race(items.map(processItem)); // ruleid: javascript-unbounded-concurrent-fanout

await pMap(items, processItem, { concurrency: 8 });
