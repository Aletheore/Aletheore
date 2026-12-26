for (Item item : items) {
  // ruleid-next-line: java-database-query-in-loop
  repository.findById(item.id());
}
