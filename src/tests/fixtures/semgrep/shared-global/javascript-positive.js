function onRequest(key, value) {
  // ruleid-next-line: javascript-shared-global-mutation
  globalThis.cache[key] = value
}
