function onRequest(key, value) {
  // ruleid-next-line: javascript-shared-global-mutation
  globalThis.cache[key] = value
}

const sharedCache = {};
async function onRequestWithModuleCache(key, value) {
  await refreshCache();
  // ruleid-next-line: javascript-shared-global-mutation
  sharedCache[key] = value;
}
