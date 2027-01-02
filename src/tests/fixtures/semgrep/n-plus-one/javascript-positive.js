for (const item of items) {
  // ruleid-next-line: javascript-database-query-in-loop
  await prisma.child.findMany({ where: { parentId: item.id } })
}
