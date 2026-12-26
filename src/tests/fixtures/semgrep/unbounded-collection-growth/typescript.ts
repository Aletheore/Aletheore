const items: unknown[] = [];
while (true) {
  items.push(readNext()); // ruleid: javascript-unbounded-collection-growth
}
for (let i = 0; i < limit; i++) items.push(readNext());
