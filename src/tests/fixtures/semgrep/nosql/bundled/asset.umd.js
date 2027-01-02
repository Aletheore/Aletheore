function bundledAsset(query, collection) {
  // ok: javascript-nosql-injection
  collection.find(query);
}
