declare const items: string[];
declare function processItem(item: string): Promise<void>;

await Promise.allSettled(items.map(processItem)); // ruleid: javascript-unbounded-concurrent-fanout

await pMap(items, processItem, { concurrency: 8 });
