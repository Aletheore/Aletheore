await Promise.all(items.map(processItem)); // ruleid: javascript-unbounded-concurrent-fanout

await pMap(items, processItem, { concurrency: 8 });
