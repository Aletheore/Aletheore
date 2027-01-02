const children = await prisma.child.findMany({ where: { parentId: { in: ids } } })
for (const item of items) { consume(children) }
