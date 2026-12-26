declare const items: Array<{ id: number }>;
declare const prisma: { child: { findMany(options: unknown): Promise<unknown> } };
for (const item of items) {
  // ruleid-next-line: javascript-database-query-in-loop
  await prisma.child.findMany({ where: { parentId: item.id } });
}
