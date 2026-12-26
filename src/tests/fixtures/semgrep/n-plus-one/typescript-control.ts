declare const ids: number[];
declare const items: Array<{ id: number }>;
declare const prisma: { child: { findMany(options: unknown): Promise<unknown> } };
const children = await prisma.child.findMany({ where: { parentId: { in: ids } } });
for (const item of items) { consume(children, item); }
